"""编排 API 工具执行、调试样例与附件发布。"""

import time
from uuid import uuid4

import requests
from billiard.exceptions import SoftTimeLimitExceeded
from blueapps.utils.logger import logger
from django.conf import settings
from django.db import DatabaseError, transaction
from django.utils import timezone
from django.utils.translation import gettext

from core.exceptions import ValidationError
from core.utils.tool_errors import upstream_error, upstream_failed
from services.web.tool import attachments
from services.web.tool.constants import (
    ApiResultKind,
    ApiToolErrorType,
    ToolExecutionMode,
    ToolExecutionSource,
    ToolExecutionStatus,
)
from services.web.tool.execution_context import (
    ApiExecutionContext,
    ExecutionInputData,
    record_exchange,
)

# 兼容历史模块拆分前从这里导入鉴权和附件响应的调用方。
from services.web.tool.execution_history import (  # noqa: F401
    PREVIEW_CONTENT_TYPES,
    ToolExecutionAccess,
    attachment_metadata,
    attachment_response,
    execution_detail,
    execution_summary,
)
from services.web.tool.execution_state import finish_execution, sync_recovery_window
from services.web.tool.executor.http_response import (
    ApiHttpPayloadError,
    legacy_sync_result,
    parse_http_payload,
)
from services.web.tool.executor.model import ApiToolExecuteResult
from services.web.tool.executor.response_projection import public_result
from services.web.tool.models import ToolExecution, ToolExecutionAttachment
from services.web.tool.observability import report_execution_stage


class PendingAttachments:
    """管理本轮上传的附件，完整响应发布前仅保留候选元数据。"""

    def __init__(self, ensure_execution):
        self.ensure_execution = ensure_execution
        self.storage = None
        self.pending = []
        self._committed = False
        self._publish_database = None

    def add(self, spool, metadata):
        uid = uuid4()
        try:
            if self.storage is None:
                self.storage = attachments.private_attachment_storage()
            execution = self.ensure_execution()
            key = attachments.attachment_key(execution.uid, uid, storage=self.storage)
            attachment = ToolExecutionAttachment(execution=execution, uid=uid, storage_key=key, **metadata)
            # 上传报错时远端可能已写入，先记下键以便清理本轮所有对象。
            self.pending.append(attachment)
            attachments.write_attachment(key, spool, storage=self.storage)
        except attachments.AttachmentRepositoryUnverified:
            report_execution_stage("attachment_error", "unverified")
            raise ApiHttpPayloadError(gettext("附件仓库未确认私有，请联系管理员")) from None
        except SoftTimeLimitExceeded:
            raise
        except Exception as error:
            report_execution_stage("attachment_error", "failed")
            logger.warning("API tool attachment storage failed: %s", type(error).__name__)
            raise ApiHttpPayloadError(gettext("文件转存失败"), retryable=True) from None

    def publish(self, *, using):
        """与终态同事务登记附件，提交后解除本批对象的清理。"""
        if self.pending:
            self._publish_database = using
            ToolExecutionAttachment.objects.db_manager(using).bulk_create(self.pending)
            # 先解除本轮的清理，再运行可能阻塞在监控投递上的提交回调。
            transaction.on_commit(self._mark_committed, using=using)

    def _mark_committed(self):
        self._committed = True

    def discard(self):
        if self._committed:
            return
        published = set()
        if self._publish_database is not None:
            # 软时限可落在数据库提交与 on_commit 回调之间。仅清理数据库确认未登记的键。
            try:
                published = set(
                    ToolExecutionAttachment.objects.using(self._publish_database)
                    .filter(uid__in=[attachment.uid for attachment in self.pending])
                    .values_list("uid", flat=True)
                )
            except DatabaseError:
                logger.warning("Could not verify API tool attachment publication before cleanup")
                return
        for attachment in self.pending:
            if attachment.uid in published:
                continue
            try:
                attachments.delete_attachment(attachment.storage_key)
            except SoftTimeLimitExceeded:
                raise
            except Exception as error:
                logger.warning(
                    "Could not clean unpublished API tool attachment %s: %s", attachment.uid, type(error).__name__
                )
        self.pending.clear()


def input_summary(config, params):
    values = {variable.raw_name: variable.value for variable in params.tool_variables}
    summary = []
    for variable in config.input_variable:
        if variable.is_empty(values.get(variable.raw_name)):
            continue
        item = {
            "raw_name": variable.raw_name,
            "display_name": variable.display_name,
            "hidden": not variable.is_show,
            "refillable": variable.is_show,
        }
        if variable.is_show:
            item["value"] = values[variable.raw_name]
        summary.append(item)
    return ExecutionInputData(summary=summary).model_dump(exclude_unset=True)


def _execution_scope(scope):
    """执行记录统一用空串表示未指定的范围字段，场景 ID 也按字符串存储。"""
    return {"scope_type": scope.scope_type if scope else "", "scope_id": str(scope.scope_id or "") if scope else ""}


def adopted_debug_execution(config, *, namespace, username, scope, tool_uid=None):
    """锁定当前用户为该工具生成的成功样例，避免多个草稿重复采纳。"""
    output = config.get("output_config", {})
    sample_id = output.get("last_debug_execution_id")
    if not sample_id:
        return None
    sample = (
        ToolExecution.objects.select_for_update()
        .filter(
            uid=sample_id,
            namespace=namespace,
            created_by=username,
            source=ToolExecutionSource.DEBUG,
            status=ToolExecutionStatus.SUCCEEDED,
            tool_uid=str(tool_uid or ""),
        )
        .first()
    )
    if sample is None:
        raise ValidationError(gettext("调试样例不可用于当前工具或范围"))
    # 先核对创建人，再提示范围差异，避免向其他用户泄露样例信息。
    if _execution_scope(scope) != {"scope_type": sample.scope_type, "scope_id": sample.scope_id}:
        raise ValidationError(gettext("调试样例与工具管理范围不一致，请在对应平台或场景重新调试"))
    actual_kind = sample.context_data.get("result_kind")
    if actual_kind not in ApiResultKind.values:
        raise ValidationError(gettext("调试样例缺少有效结果"))
    result_schema = output.setdefault("result_schema", {})
    expected_kind = result_schema.get("kind")
    if expected_kind and expected_kind != actual_kind:
        raise ValidationError(gettext("调试样例的结果类型与保存配置不一致"))
    result_schema["kind"] = actual_kind
    return sample


def create_execution(*, namespace, tool_uid, username, scope, source, mode, config, params, **schedule):
    return ToolExecution.objects.create(
        namespace=namespace,
        tool_uid=tool_uid or "",
        created_by=username,
        **_execution_scope(scope),
        source=source,
        execution_mode=mode,
        input_data=input_summary(config, params),
        **schedule,
    )


def execute_sync(executor, params, *, namespace, tool_uid, username, scope, source, record_history):
    execution = None

    def ensure_execution():
        nonlocal execution
        if execution is None:
            execution = create_execution(
                namespace=namespace,
                tool_uid=tool_uid,
                username=username,
                scope=scope,
                source=source,
                mode=ToolExecutionMode.SYNC,
                deadline_at=timezone.now() + sync_recovery_window(),
                config=executor.config,
                params=params,
                status=ToolExecutionStatus.PROCESSING,
                context_data=ApiExecutionContext(history_visible=record_history).model_dump(exclude_defaults=True),
            )
        return execution

    request = executor.prepare_request(params)
    if record_history:
        ensure_execution()
    # 翻页只在返回文件时创建隐藏的父记录，供附件鉴权使用。
    pending = PendingAttachments(ensure_execution)
    deadline = time.monotonic() + settings.API_TOOL_EXECUTE_DEFAULT_TIMEOUT
    auth_config = executor.config.api_config.auth_config.model_dump()
    status_code = None
    published = False
    try:
        # 同步接口允许同源重定向，并沿用 Requests 字符集及非 JSON 的响应契约。
        with executor.request_stream(request, allow_redirects=True) as response:
            status_code = response.status_code
            payload = parse_http_payload(response, on_file=pending.add, deadline=deadline, legacy_sync_json=True)
        record_exchange(execution, "submit", request, auth_config, status_code, payload)
        failed = upstream_failed(status_code, payload.result)
        succeeded = not failed and payload.kind is not None
        message = "" if succeeded else gettext("上游返回异常")
        if failed:
            payload.result = public_result(payload.result, request, auth_config, failure=True)
            message = upstream_error(payload.result, status_code)
        # 完整调试和混合附件会持久化 JSON，历史与即时响应必须使用同一份脱敏结果。
        # 普通同步 JSON 不保存结果，保留既有响应契约。
        publish_result = execution is not None and (source == ToolExecutionSource.DEBUG or bool(pending.pending))
        result = None
        if publish_result and succeeded:
            result = public_result(payload.result, request, auth_config)
        if execution is not None:
            finished = finish_execution(
                execution,
                ToolExecutionStatus.SUCCEEDED if succeeded else ToolExecutionStatus.FAILED,
                message=message,
                result=result,
                pending_files=pending if succeeded else None,
                result_kind=payload.kind if succeeded else None,
            )
            published = succeeded and finished
            if not finished:
                raise ApiHttpPayloadError(gettext("执行记录已失效"))
        if publish_result:
            return {
                "execution_id": execution.uid,
                "status_code": status_code,
                "result": result if succeeded else payload.result,
                "attachments": [attachment_metadata(attachment) for attachment in pending.pending] if succeeded else [],
            }
        return legacy_sync_result(status_code, payload).model_dump()
    except (requests.RequestException, ApiHttpPayloadError) as error:
        # 日志正文要能区分未取得响应和后续处理失败，异常正文和请求内容可能携带凭据。
        logger.warning(
            "API tool sync failed: execution_uid=%s stage=%s error_type=%s upstream_http_status=%s",
            execution.uid if execution is not None else "-",
            "request" if status_code is None else "response",
            type(error).__name__,
            status_code if status_code is not None else "-",
        )
        record_exchange(execution, "submit", request, auth_config, status_code, error=error)
        status_code = status_code if status_code is not None else 500
        message = str(error) if isinstance(error, ApiHttpPayloadError) else gettext("调用上游接口失败")
        if execution is not None:
            finish_execution(execution, ToolExecutionStatus.FAILED, message=message)
        failure = ApiToolExecuteResult(
            status_code=status_code,
            result=None,
            err_type=ApiToolErrorType.REQUEST_ERROR,
            message=message,
        ).model_dump()
        if source == ToolExecutionSource.DEBUG and execution is not None:
            failure.update(execution_id=execution.uid, attachments=[])
        return failure
    finally:
        if not published:
            pending.discard()
