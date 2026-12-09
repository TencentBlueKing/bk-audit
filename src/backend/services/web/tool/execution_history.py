"""按执行记录及其范围授权读取历史、详情和附件。"""

from datetime import timedelta

from django.db.models import Q
from django.http import FileResponse
from django.utils import timezone
from rest_framework.exceptions import NotFound, PermissionDenied

from core.exceptions import PermissionException, ValidationError
from services.web.common.constants import BindingResourceType
from services.web.common.scope_permission import ScopeContext, ScopePermission
from services.web.tool.attachments import open_attachment
from services.web.tool.constants import (
    ToolExecutionSource,
    ToolExecutionStatus,
    ToolExecutionTaskType,
)
from services.web.tool.models import Tool, ToolExecution, ToolExecutionAttachment
from services.web.tool.permissions import (
    require_debug_tool_scope,
    require_tool_management_scope,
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
