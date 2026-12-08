"""编排 API 工具执行与结果发布，按执行记录的范围授权回读。"""
import hashlib
import hmac
import json
import time
from datetime import timedelta
from uuid import uuid4

import requests
from blueapps.utils.logger import logger
from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.http import FileResponse
from django.utils import timezone
from django.utils.translation import gettext
from rest_framework.exceptions import NotFound, PermissionDenied

from core.exceptions import PermissionException, ValidationError
from services.web.common.constants import BindingResourceType
from services.web.common.scope_permission import ScopeContext, ScopePermission
from services.web.tool import attachments
from services.web.tool.attachments import open_attachment
from services.web.tool.constants import (
    ApiResultKind,
    ApiToolConfig,
    ApiToolErrorType,
    ToolExecutionMode,
    ToolExecutionSource,
    ToolExecutionStatus,
    ToolExecutionTaskType,
)
from services.web.tool.executor.http_response import (
    ApiHttpPayloadError,
    parse_http_payload,
)
from services.web.tool.executor.model import ApiToolExecuteResult
from services.web.tool.models import Tool, ToolExecution, ToolExecutionAttachment
from services.web.tool.observability import (
    EXECUTION_TERMINAL_STATUSES,
    ExecutionTerminalSnapshot,
    duration_ms,
    report_execution_terminals_on_commit,
)
from services.web.tool.permissions import (
    require_debug_tool_scope,
    require_tool_management_scope,
    validate_debug_sample_scope,
)

PREVIEW_CONTENT_TYPES = {
    "application/json",
    "application/pdf",
    "image/gif",
    "image/jpeg",
    "image/png",
    "image/webp",
    "text/csv",
    "text/html",
    "text/markdown",
    "text/plain",
}


class ToolExecutionAccess:
    """历史、详情和附件同时校验记录归属及其原范围的当前权限。

    执行记录用于确定权限检查对象，离开原场景或丧失管理权限后也会失去历史产物的访问权。
    """

    def __init__(self, namespace, username):
        self.namespace = namespace
        self.username = username
        self.permission = ScopePermission(username)
        self._tools = {}

    def _records(self):
        # SoftDeleteModel 的默认查询器排除已删除父记录，附件继承这条边界。
        if not self.username:
            return ToolExecution.objects.none()
        return ToolExecution.objects.filter(
            namespace=self.namespace, created_by=self.username, task_type=ToolExecutionTaskType.API_TOOL
        )

    def _can_access(self, source, tool_uid, scope_type, scope_id):
        try:
            # 工具可能已经迁移命名空间，使用当前版本核验，记录仍以执行时的范围为准。
            if tool_uid not in self._tools:
                self._tools[tool_uid] = Tool.last_version_tool(tool_uid) if tool_uid else None
            tool = self._tools[tool_uid]
            if tool_uid and (tool is None or tool.namespace != self.namespace):
                return False
            if source == ToolExecutionSource.SQUARE:
                if not tool or not scope_type:
                    return False
                return self.permission.check_resource_permission(
                    BindingResourceType.TOOL,
                    tool_uid,
                    scope=ScopeContext(scope_type, scope_id),
                    raise_exception=False,
                )
            if source != ToolExecutionSource.DEBUG:
                return False
            # 调试草稿可以没有工具 UID，此时继续检查原范围对应的工具管理权限。
            if tool:
                require_debug_tool_scope(self.username, tool, scope_type, scope_id)
            else:
                require_tool_management_scope(self.username, scope_type, scope_id)
            return True
        except (PermissionDenied, PermissionException, ValidationError):
            return False

    def _assert_can_access(self, execution):
        # 用同一响应处理无权限与未知 ID，避免详情和附件暴露记录存在性。
        if not self._can_access(execution.source, execution.tool_uid, execution.scope_type, execution.scope_id):
            raise NotFound()

    def list_queryset(self, filters):
        queryset = self._records().filter(
            Q(context_data__history_visible__isnull=True) | Q(context_data__history_visible=True)
        )
        for name in ("source", "tool_uid", "execution_mode", "scope_type", "scope_id"):
            if name in filters:
                queryset = queryset.filter(**{name: filters[name]})
        # 先按唯一授权组合筛选，分页总数和页内容都只包含当前仍可访问的记录。
        authorization_fields = ("source", "tool_uid", "scope_type", "scope_id")
        visible = Q(pk__in=[])
        for authorization in queryset.order_by().values_list(*authorization_fields).distinct():
            if self._can_access(*authorization):
                visible |= Q(**dict(zip(authorization_fields, authorization)))
        return queryset.filter(visible).only(
            "uid",
            "source",
            "tool_uid",
            "scope_type",
            "scope_id",
            "execution_mode",
            "status",
            "created_at",
            "finished_at",
            "input_data",
        )

    def get(self, public_id):
        execution = self._records().filter(uid=public_id).first()
        if not execution:
            raise NotFound()
        self._assert_can_access(execution)
        return execution

    def get_attachment(self, public_id):
        """通过可见父记录定位附件，校验通过后才能读取存储。"""
        attachment = (
            ToolExecutionAttachment.objects.select_related("execution")
            .filter(uid=public_id, execution__in=self._records())
            .first()
        )
        if not attachment:
            raise NotFound()
        self._assert_can_access(attachment.execution)
        return attachment


def execution_summary(execution, now):
    duration = ((execution.finished_at or now) - execution.created_at) // timedelta(milliseconds=1)
    return {
        "execution_id": execution.uid,
        "source": execution.source,
        "tool_uid": execution.tool_uid,
        "scope_type": execution.scope_type,
        "scope_id": execution.scope_id,
        "execution_mode": execution.execution_mode,
        "status": execution.status,
        "submitted_at": execution.created_at,
        "duration_ms": max(duration, 0),
        "input_summary": execution.input_data.get("summary", []),
    }


def execution_detail(execution):
    return {
        **execution_summary(execution, timezone.now()),
        "updated_at": execution.updated_at or execution.created_at,
        "finished_at": execution.finished_at,
        "message": execution.message,
        "result": execution.output_data if execution.status == ToolExecutionStatus.SUCCEEDED else None,
        "attachments": [attachment_metadata(attachment) for attachment in execution.attachments.order_by("pk")],
    }


def _content_type(attachment):
    return attachment.content_type.split(";", maxsplit=1)[0].strip().lower()


def attachment_metadata(attachment):
    return {
        "attachment_id": attachment.uid,
        "filename": attachment.filename,
        "content_type": attachment.content_type,
        "size_bytes": attachment.size_bytes,
        "previewable": _content_type(attachment) in PREVIEW_CONTENT_TYPES,
    }


def attachment_response(attachment, disposition):
    """读取已授权文件，仅允许指定媒体类型内联预览。"""
    file = open_attachment(attachment.storage_key, expected_size=attachment.size_bytes)
    content_type = _content_type(attachment)
    as_attachment = disposition != "inline" or content_type not in PREVIEW_CONTENT_TYPES
    try:
        response = FileResponse(
            file,
            as_attachment=as_attachment,
            filename=attachment.filename,
            content_type=attachment.content_type,
            headers={
                "Cache-Control": "private, no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )
        if content_type == "text/html":
            response.headers["Content-Security-Policy"] = "sandbox"
        return response
    except Exception:
        file.close()
        raise


class PendingAttachments:
    """管理本轮上传的附件，完整响应发布前仅保留候选元数据。"""

    def __init__(self, ensure_execution):
        self.ensure_execution = ensure_execution
        self.storage = None
        self.pending = []
        self._committed = False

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
            raise ApiHttpPayloadError(gettext("附件仓库未确认私有，请联系管理员")) from None
        except Exception as error:
            logger.warning("API tool attachment storage failed: %s", type(error).__name__)
            raise ApiHttpPayloadError(gettext("文件转存失败"), retryable=True) from None

    def publish(self, *, using):
        """与终态同事务登记附件，提交后解除本批对象的清理。"""
        if self.pending:
            ToolExecutionAttachment.objects.bulk_create(self.pending)
            # 先解除本轮的清理，再运行可能阻塞在监控投递上的提交回调。
            transaction.on_commit(self._mark_committed, using=using)

    def _mark_committed(self):
        self._committed = True

    def discard(self):
        if self._committed:
            return
        for attachment in self.pending:
            try:
                attachments.delete_attachment(attachment.storage_key)
            except Exception as error:
                logger.warning(
                    "Could not clean unpublished API tool attachment %s: %s", attachment.uid, type(error).__name__
                )
        self.pending.clear()


def input_summary(config, params):
    values = {variable["raw_name"]: variable.get("value") for variable in params.get("tool_variables", [])}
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


@transaction.atomic
def finish_execution(
    execution,
    status,
    *,
    message="",
    result=None,
    pending_files: PendingAttachments | None = None,
    result_kind=None,
    expected=ToolExecutionStatus.PROCESSING,
):
    """锁住仍处于预期状态的记录，原子发布终态及完整附件清单。"""
    # 重复轮询可能已完成上传，只有赢得终态的轮询能写入结果和附件记录。
    record = ToolExecution.objects.select_for_update().filter(pk=execution.pk, status=expected).first()
    if not record:
        return False
    record.status = status
    record.finished_at = timezone.now()
    record.next_poll_at = None
    record.message = message
    record.output_data = result
    update_fields = ["status", "finished_at", "next_poll_at", "message", "output_data"]
    if result_kind is not None:
        record.context_data = {**record.context_data, "result_kind": result_kind}
        update_fields.append("context_data")
    record.save(update_fields=update_fields)
    if pending_files is not None:
        pending_files.publish(using=record._state.db)
    if (
        record.task_type == ToolExecutionTaskType.API_TOOL
        and expected in (ToolExecutionStatus.SUBMITTING, ToolExecutionStatus.PROCESSING)
        and status in EXECUTION_TERMINAL_STATUSES
    ):
        report_execution_terminals_on_commit(
            ExecutionTerminalSnapshot(
                source=record.source,
                execution_mode=record.execution_mode,
                status=status,
                count=1,
                total_duration_ms=duration_ms(record.created_at, record.finished_at),
            ),
            using=record._state.db,
        )
    return True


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
    status_code = 500
    published = False
    try:
        # 旧同步接口允许重定向，并沿用 Requests 字符集及非 JSON 的响应契约。
        with executor.request_stream(request, allow_redirects=True) as response:
            status_code = response.status_code
            payload = parse_http_payload(response, on_file=pending.add, deadline=deadline, legacy_sync_json=True)
        succeeded = 200 <= status_code < 300 and payload.kind is not None
        message = "" if succeeded else gettext("上游返回异常")
        if execution is not None:
            save_result = succeeded and (pending.pending or source == ToolExecutionSource.DEBUG)
            published = finish_execution(
                execution,
                ToolExecutionStatus.SUCCEEDED if succeeded else ToolExecutionStatus.FAILED,
                message=message,
                result=payload.result if save_result else None,
                pending_files=pending,
                result_kind=payload.kind if succeeded else None,
            )
            if not published:
                raise ApiHttpPayloadError(gettext("执行记录已失效"))
        if execution is not None and (source == ToolExecutionSource.DEBUG or pending.pending):
            return {
                "execution_id": execution.uid,
                "status_code": status_code,
                "result": payload.result if succeeded else None,
                "attachments": [attachment_metadata(attachment) for attachment in pending.pending] if succeeded else [],
            }
        return ApiToolExecuteResult(
            status_code=status_code,
            result=payload.result,
            err_type=ApiToolErrorType.NONE
            if payload.kind == ApiResultKind.JSON
            else ApiToolErrorType.NON_JSON_RESPONSE,
            message=payload.non_json_excerpt,
        ).model_dump()
    except (requests.RequestException, ApiHttpPayloadError) as error:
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
