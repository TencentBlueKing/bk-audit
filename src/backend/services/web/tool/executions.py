"""编排 API 工具执行、调试样例与附件发布。"""

import hashlib
import hmac
import json
import time
from uuid import uuid4

import requests
from billiard.exceptions import SoftTimeLimitExceeded
from blueapps.utils.logger import logger
from django.conf import settings
from django.db import DatabaseError, transaction
from django.utils.translation import gettext

from core.exceptions import ValidationError
from services.web.common.scope_permission import ScopeContext
from services.web.tool import attachments
from services.web.tool.constants import (
    ApiResultKind,
    ApiToolConfig,
    ApiToolErrorType,
    ToolExecutionMode,
    ToolExecutionSource,
    ToolExecutionStatus,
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
from services.web.tool.execution_state import finish_execution
from services.web.tool.executor.http_response import (
    ApiHttpPayloadError,
    legacy_sync_result,
    parse_http_payload,
)
from services.web.tool.executor.model import ApiToolExecuteResult
from services.web.tool.executor.response_projection import public_result
from services.web.tool.models import ToolExecution, ToolExecutionAttachment
from services.web.tool.observability import report_execution_stage
from services.web.tool.permissions import validate_debug_sample_scope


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
        if variable.raw_name not in values or values[variable.raw_name] is None:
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
    return {"summary": summary}


def _debug_config_digest(config):
    saved = config.model_dump(mode="json", exclude={"output_config": {"result_schema", "last_debug_execution_id"}})
    canonical = json.dumps(saved, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hmac.new(
        settings.SECRET_KEY.encode("utf-8"), b"api-tool/debug-config/v1\0" + canonical, hashlib.sha256
    ).hexdigest()


def adopted_debug_execution(config, *, namespace, username, scope, tool_uid=None):
    """Lock and verify the successful draft adopted by a tool save."""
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
            scope_type=scope.scope_type if scope else "",
            scope_id=(str(scope.scope_id) if scope.scope_id else "") if scope else "",
        )
        .first()
    )
    if sample is None:
        raise ValidationError(gettext("调试样例不可用于当前工具或范围"))
    config_model = ApiToolConfig.model_validate(config)
    if sample.context_data.get("debug_config_digest") != _debug_config_digest(config_model):
        raise ValidationError(gettext("工具配置已变更，请重新完整调试"))
    actual_kind = sample.context_data.get("result_kind")
    if actual_kind not in ApiResultKind.values:
        raise ValidationError(gettext("调试样例缺少有效结果"))
    result_schema = output.setdefault("result_schema", {})
    expected_kind = result_schema.get("kind")
    if expected_kind and expected_kind != actual_kind:
        raise ValidationError(gettext("调试样例的结果类型与保存配置不一致"))
    result_schema["kind"] = actual_kind
    return sample


def validate_saved_debug_sample_scope(config, binding):
    """可见范围变更时重看已采纳样例的范围，保留原调试人和配置指纹。"""
    sample_id = config.get("output_config", {}).get("last_debug_execution_id")
    if not sample_id:
        return
    sample_scope = (
        ToolExecution.objects.filter(uid=sample_id, tool_uid=binding.resource_id, source=ToolExecutionSource.DEBUG)
        .values_list("scope_type", "scope_id")
        .first()
    )
    if sample_scope and sample_scope[0]:
        validate_debug_sample_scope(binding, ScopeContext(*sample_scope))


def create_execution(*, namespace, tool_uid, username, scope, source, mode, config, params, **schedule):
    if source == ToolExecutionSource.DEBUG:
        context = schedule.setdefault("context_data", {})
        context["debug_config_digest"] = _debug_config_digest(config)
    return ToolExecution.objects.create(
        namespace=namespace,
        tool_uid=tool_uid or "",
        created_by=username,
        scope_type=scope.scope_type if scope else "",
        scope_id=(scope.scope_id or "") if scope else "",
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
                config=executor.config,
                params=params,
                status=ToolExecutionStatus.PROCESSING,
                context_data={"history_visible": record_history},
            )
        return execution

    request = executor.prepare_request(params)
    if record_history:
        ensure_execution()
    # 关闭历史时，仍为文件分配父记录以校验下载权限，纯 JSON 则沿用无历史执行。
    pending = PendingAttachments(ensure_execution)
    deadline = time.monotonic() + settings.API_TOOL_EXECUTE_DEFAULT_TIMEOUT
    status_code = None
    published = False
    try:
        # 同步接口允许同源重定向，并沿用 Requests 字符集及非 JSON 的响应契约。
        with executor.request_stream(request, allow_redirects=True) as response:
            status_code = response.status_code
            payload = parse_http_payload(response, on_file=pending.add, deadline=deadline, legacy_sync_json=True)
        succeeded = 200 <= status_code < 300 and payload.kind is not None
        message = "" if succeeded else gettext("上游返回异常")
        # 完整调试和混合附件会持久化 JSON，历史与即时响应必须使用同一份脱敏结果。
        # 普通同步 JSON 不保存结果，保留既有响应契约。
        publish_result = execution is not None and (source == ToolExecutionSource.DEBUG or bool(pending.pending))
        result = None
        if publish_result and succeeded:
            result = public_result(payload.result, request, executor.config.api_config.auth_config.model_dump())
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
                "result": result,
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
        status_code = status_code if status_code is not None else 500
        message = str(error) if isinstance(error, ApiHttpPayloadError) else gettext("调用上游接口失败")
        if execution is not None:
            finish_execution(execution, ToolExecutionStatus.FAILED, message=message)
            if source == ToolExecutionSource.DEBUG:
                return {"execution_id": execution.uid, "status_code": status_code, "result": None, "attachments": []}
        return ApiToolExecuteResult(
            status_code=status_code,
            result=None,
            err_type=ApiToolErrorType.REQUEST_ERROR,
            message=message,
        ).model_dump()
    finally:
        if not published:
            pending.discard()
