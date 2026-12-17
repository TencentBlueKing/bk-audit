"""按执行记录及其范围授权读取历史、详情和附件。"""

from collections import defaultdict
from datetime import timedelta
from io import BytesIO
from pathlib import Path

from django.conf import settings
from django.db.models import F, Prefetch, Q
from django.db.models.functions import Coalesce
from django.http import FileResponse
from django.utils import timezone
from django.utils.translation import gettext
from rest_framework.exceptions import NotFound

from apps.meta.constants import SystemAuditStatusEnum
from apps.meta.models import System
from apps.permission.handlers.actions import ActionEnum
from core.exceptions import ApiResultError, ValidationError
from core.exporter.report import (
    ReportContentFormat,
    ReportDocumentExporter,
    ReportExportError,
)
from services.web.common.constants import BindingResourceType, ScopeType
from services.web.common.scope_permission import ScopeContext, ScopePermission
from services.web.scene.constants import BindingType, SceneStatus
from services.web.scene.filters import BindingMetadataHelper
from services.web.scene.models import ResourceBindingScene, Scene
from services.web.tool.attachments import open_attachment
from services.web.tool.constants import (
    ToolExecutionSource,
    ToolExecutionStatus,
    ToolExecutionTaskType,
)
from services.web.tool.execution_context import upstream_response
from services.web.tool.models import Tool, ToolExecution, ToolExecutionAttachment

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


def latest_tools(tool_uids, *, include_config=True):
    # 先查当前版本，再检查命名空间，避免工具迁出后重新匹配到旧版本。
    if not tool_uids:
        return {}
    fields = ("uid", "namespace", "config") if include_config else ("uid", "namespace")
    return {tool.uid: tool for tool in Tool.all_latest_tools().filter(uid__in=tool_uids).only(*fields).order_by()}


class ToolExecutionAccess:
    """历史、详情和附件同时校验记录归属及其原范围的当前权限。

    执行记录用于确定权限检查对象，离开原场景或丧失管理权限后也会失去历史产物的访问权。
    """

    def __init__(self, namespace, username):
        self.namespace = namespace
        self.username = username
        self.permission = ScopePermission(username)
        self.tools = {}

    def _records(self):
        # SoftDeleteModel 的默认查询器排除已删除父记录，附件继承这条边界。
        if not self.username:
            return ToolExecution.objects.none()
        return ToolExecution.objects.filter(
            namespace=self.namespace, created_by=self.username, task_type=ToolExecutionTaskType.API_TOOL
        )

    @staticmethod
    def _authorization(execution):
        return execution.source, execution.tool_uid, execution.scope_type, execution.scope_id

    def _authorization_scopes(self, authorizations, bindings):
        scopes = {}
        for key in authorizations:
            source, tool_uid, scope_type, scope_id = key
            tool = self.tools.get(tool_uid)
            if tool_uid and (not tool or tool_uid not in bindings):
                continue
            if source == ToolExecutionSource.SQUARE and (not tool or not scope_type):
                continue
            if source not in {ToolExecutionSource.SQUARE, ToolExecutionSource.DEBUG}:
                continue
            try:
                scopes[key] = ScopeContext(scope_type, scope_id) if scope_type else None
            except ValidationError:
                continue

        return scopes

    def _prefetch_permissions(self, scopes, bindings):
        view_scopes = {scope for key, scope in scopes.items() if key[0] == ToolExecutionSource.SQUARE}
        debug_scopes = {scope for key, scope in scopes.items() if key[0] == ToolExecutionSource.DEBUG}
        managed_scopes = {
            scope
            for key, scope in scopes.items()
            if key[0] == ToolExecutionSource.DEBUG
            and scope
            and scope.scope_type == ScopeType.SCENE
            and (key[1] not in bindings or bindings[key[1]].binding_type != BindingType.PLATFORM_BINDING)
        }
        scene_ids = {
            int(scope.scope_id) for scope in view_scopes | debug_scopes if scope and scope.scope_type == ScopeType.SCENE
        }
        active_scene_names = (
            dict(
                Scene.objects.filter(scene_id__in=scene_ids, status=SceneStatus.ENABLED).values_list("scene_id", "name")
            )
            if scene_ids
            else {}
        )
        debug_system_ids = {scope.scope_id for scope in debug_scopes if scope and scope.scope_type == ScopeType.SYSTEM}
        active_systems = (
            set(
                System.objects.filter(
                    system_id__in=debug_system_ids, audit_status=SystemAuditStatusEnum.ACCESSED
                ).values_list("system_id", flat=True)
            )
            if debug_system_ids
            else set()
        )
        platform_admin = bool(debug_scopes) and self.permission.permission.has_action_any_permission(
            ActionEnum.MANAGE_PLATFORM
        )
        self.permission.prefetch_specific_scopes(
            (
                (ActionEnum.VIEW_SCENE, {scope for scope in view_scopes if scope.scope_type == ScopeType.SCENE}),
                (ActionEnum.VIEW_SYSTEM, {scope for scope in view_scopes if scope.scope_type == ScopeType.SYSTEM}),
                (ActionEnum.MANAGE_SCENE, managed_scopes),
            ),
            active_scene_names=active_scene_names,
        )

        return active_scene_names.keys(), active_systems, platform_admin

    def _allowed_authorizations(self, authorizations, *, include_config=False):
        self.tools = latest_tools({uid for _, uid, _, _ in authorizations if uid}, include_config=include_config)
        self.tools = {uid: tool for uid, tool in self.tools.items() if tool.namespace == self.namespace}
        bindings = BindingMetadataHelper.get_binding_map(
            BindingResourceType.TOOL,
            self.tools,
            prefetch_related=(
                Prefetch(
                    "binding_scenes",
                    queryset=ResourceBindingScene.objects.filter(scene__is_deleted=False),
                    to_attr="nondeleted_scene_links",
                ),
                "binding_systems",
            ),
        )

        scopes = self._authorization_scopes(authorizations, bindings)
        active_scenes, active_systems, platform_admin = self._prefetch_permissions(scopes, bindings)
        for key, scope in scopes.items():
            source, tool_uid, _, _ = key
            binding = bindings.get(tool_uid)
            if source == ToolExecutionSource.SQUARE:
                if self.permission.check_binding_visibility(
                    binding,
                    self.permission.get_scene_ids(scope, ActionEnum.VIEW_SCENE),
                    self.permission.get_system_ids(scope, ActionEnum.VIEW_SYSTEM),
                ):
                    yield key
                continue

            # 新草稿按 scene_id 区分入口，已保存工具以绑定为准。旧平台记录可能带有当时的浏览范围。
            if scope and scope.scope_type == ScopeType.SCENE and int(scope.scope_id) not in active_scenes:
                continue
            if scope and scope.scope_type == ScopeType.SYSTEM and scope.scope_id not in active_systems:
                continue
            scene_scope = scope and scope.scope_type == ScopeType.SCENE
            platform = binding.binding_type == BindingType.PLATFORM_BINDING if binding else not scene_scope
            if platform:
                if platform_admin:
                    yield key
                continue
            if not scene_scope or (
                binding and not any(link.scene_id == int(scope.scope_id) for link in binding.nondeleted_scene_links)
            ):
                continue
            if self.permission.get_scene_ids(scope, ActionEnum.MANAGE_SCENE):
                yield key

    def _assert_can_access(self, execution):
        # 用同一响应处理无权限与未知 ID，避免详情和附件暴露记录存在性。
        authorizations = self._allowed_authorizations((self._authorization(execution),), include_config=True)
        if next(authorizations, None) is None:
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
        authorizations = list(queryset.order_by().values_list(*authorization_fields).distinct())
        allowed_by_scope = defaultdict(list)
        for source, tool_uid, scope_type, scope_id in self._allowed_authorizations(authorizations):
            allowed_by_scope[source, scope_type, scope_id].append(tool_uid)
        visible = Q(pk__in=[])
        for (source, scope_type, scope_id), tool_uids in allowed_by_scope.items():
            visible |= Q(source=source, scope_type=scope_type, scope_id=scope_id, tool_uid__in=tool_uids)
        sort = filters.get("sort") or ["-submitted_at"]
        queryset = queryset.filter(visible).alias(submitted_at=F("created_at"))
        if any(field.lstrip("-") == "duration_ms" for field in sort):
            # 在数据库分页前按耗时排序。在途记录以本次查询时刻作为结束时间。
            queryset = queryset.alias(duration_ms=Coalesce("finished_at", timezone.now()) - F("created_at"))
        # 同值时保持跨页顺序稳定，默认排序仍命中提交时间索引。
        return queryset.order_by(*sort, "-id").only(
            "uid",
            "source",
            "tool_uid",
            "scope_type",
            "scope_id",
            "execution_mode",
            "status",
            "message",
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
            .filter(uid=public_id, execution__in=self._records().filter(status=ToolExecutionStatus.SUCCEEDED))
            .first()
        )
        if not attachment:
            raise NotFound()
        self._assert_can_access(attachment.execution)
        return attachment


def _visible_input_summary(execution, tool):
    summary = execution.input_data.get("summary", [])
    if tool is None:
        return summary
    latest_fields = {
        field.get("raw_name"): field.get("is_show", True)
        for field in ((tool.config or {}).get("input_variable") or ())
        if isinstance(field, dict)
    }
    results = []
    for stored in summary:
        item = stored.copy()
        raw_name = item["raw_name"]
        if item["hidden"] or latest_fields.get(raw_name) is False:
            item.update(hidden=True, refillable=False)
            item.pop("value", None)
        elif raw_name not in latest_fields:
            item["refillable"] = False
        results.append(item)
    return results


def execution_summary(execution, now, *, tool=None):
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
        "message": execution.message,
        "input_summary": _visible_input_summary(execution, tool),
    }


def execution_detail(execution, *, tool=None):
    succeeded = execution.status == ToolExecutionStatus.SUCCEEDED
    return {
        **execution_summary(execution, timezone.now(), tool=tool),
        "updated_at": execution.updated_at or execution.created_at,
        "finished_at": execution.finished_at,
        "upstream_response": upstream_response(execution.context_data),
        "result": execution.output_data if succeeded else None,
        "attachments": [attachment_metadata(attachment) for attachment in execution.attachments.order_by("pk")]
        if succeeded
        else [],
    }


def _content_type(attachment):
    return attachment.content_type.split(";", maxsplit=1)[0].strip().lower()


_PDF_SOURCES = {"text/markdown": ReportContentFormat.MARKDOWN, "text/html": ReportContentFormat.HTML}


def _supports_pdf(attachment):
    media = _content_type(attachment)
    return media == "application/pdf" or (
        media in _PDF_SOURCES and attachment.size_bytes <= settings.API_TOOL_PDF_MAX_SOURCE_BYTES
    )


def attachment_metadata(attachment):
    return {
        "attachment_id": attachment.uid,
        "filename": attachment.filename,
        "content_type": attachment.content_type,
        "size_bytes": attachment.size_bytes,
        "export_formats": ["pdf"] if _supports_pdf(attachment) else [],
        "previewable": _content_type(attachment) in PREVIEW_CONTENT_TYPES,
    }


def _export_pdf(file, attachment):
    # 仅在鉴权和大小检查后读取正文。报告中的资源只能走公共导出器的受限策略。
    with file:
        try:
            return ReportDocumentExporter(
                title=Path(attachment.filename).stem,
                content=file.read().decode("utf-8-sig"),
                content_format=_PDF_SOURCES[_content_type(attachment)],
                allow_remote_images=False,
            ).export("PDF")
        except (UnicodeDecodeError, ReportExportError) as error:
            raise ApiResultError(message=gettext("附件导出 PDF 失败，请下载源文件")) from error


def attachment_response(attachment, disposition, export_format=None):
    """原生 PDF 沿用流式下载，只有 Markdown 和 HTML 需要在当前请求内转换。"""
    content_type = _content_type(attachment)
    if export_format and not _supports_pdf(attachment):
        raise ValidationError(gettext("附件格式不支持导出 PDF 或正文超过转换上限，请下载源文件"))
    file = open_attachment(attachment.storage_key, expected_size=attachment.size_bytes)
    filename, media = attachment.filename, attachment.content_type
    if export_format and content_type != "application/pdf":
        pdf = _export_pdf(file, attachment)
        file, filename, media = BytesIO(pdf.content), pdf.filename, pdf.content_type
    as_attachment = bool(export_format) or disposition != "inline" or content_type not in PREVIEW_CONTENT_TYPES
    try:
        response = FileResponse(
            file,
            as_attachment=as_attachment,
            filename=filename,
            content_type=media,
            headers={
                "Cache-Control": "private, no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )
        if content_type == "text/html" and not export_format:
            response.headers["Content-Security-Policy"] = "sandbox"
        return response
    except Exception:
        file.close()
        raise
