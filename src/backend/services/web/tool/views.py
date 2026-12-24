# -*- coding: utf-8 -*-
import json

from bk_resource import resource
from bk_resource.viewsets import ResourceRoute, ResourceViewSet
from blueapps.contrib.drf.utils.pagination import CustomPageNumberPagination
from django.utils.translation import gettext

from apps.permission.handlers.actions import ActionEnum
from apps.permission.handlers.drf import (
    ActionPermission,
    AnyOfPermissions,
    IAMPermission,
    InstanceActionPermission,
)
from apps.permission.handlers.resource_types import ResourceEnum
from core.exceptions import ValidationError
from core.utils.data import (
    get_request_permission_value,
    get_value_by_request,
    get_value_by_request_or_path,
    validate_request_permission_targets,
)
from core.view_sets import APIGWViewSet, UserAPIGWViewSet
from services.web.common.caller_permission import CurrentType
from services.web.common.constants import ScopeQueryField
from services.web.tool.exceptions import ToolDoesNotExist
from services.web.tool.models import Tool
from services.web.tool.openapi import ToolExecutionAutoSchema
from services.web.tool.permissions import CallerContextPermission, UseToolPermission
from services.web.tool.protocol import ExecutionProtocol
from services.web.tool.resources import ListToolExecutions

_EXECUTE_ACTIONS = {"execute", "tool_execute_debug"}
_SCENE_ADMIN_CONTACT = "，请联系场景管理员处理"


def _validate_tool_post_scope(request):
    """范围以请求体为准，拒绝重复参数给出的不同范围。"""
    for field in ScopeQueryField.values:
        if field not in request.data:
            continue
        body_value = request.data[field]
        canonical_body_value = "" if body_value is None else str(body_value)
        if any(value != canonical_body_value for value in request.query_params.getlist(field)):
            raise ValidationError(gettext("请求体与查询参数的 %(field)s 不一致") % {"field": field})


def _append_scene_admin_contact(message):
    """执行失败保留原报错，只在末尾补充联系场景管理员。"""
    if not isinstance(message, str):
        return message
    text = message.strip().rstrip("。；;，, ")
    if text == "工具不存在":
        return gettext("工具不存在，联系场景管理员")
    if not text or text.endswith("请联系场景管理员处理") or text.endswith("联系场景管理员"):
        return text or message
    return gettext("%(reason)s%(contact)s") % {"reason": text, "contact": _SCENE_ADMIN_CONTACT}


def _has_apply_url(data) -> bool:
    """权限申请链接存在时，不改原文案。"""
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except json.JSONDecodeError:
            return False
    if not isinstance(data, dict):
        return False
    if data.get("apply_url"):
        return True
    return _has_apply_url(data.get("data")) or _has_apply_url(data.get("permission"))


class ToolExecuteContactMixin:
    """只改工具执行接口的错误文案，不改统一返回封装。"""

    def handle_exception(self, exc):
        response = super().handle_exception(exc)
        if getattr(self, "action", None) not in _EXECUTE_ACTIONS or response is None:
            return response
        data = response.data
        if _has_apply_url(data):
            return response
        if isinstance(data, dict) and isinstance(data.get("message"), str):
            data["message"] = _append_scene_admin_contact(data["message"])
        elif isinstance(data, str):
            response.data = _append_scene_admin_contact(data)
        return response


class ToolViewSet(ToolExecuteContactMixin, ResourceViewSet):
    lookup_field = "uid"
    schema = ToolExecutionAutoSchema()
    execution_contract_actions = _EXECUTE_ACTIONS

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        if self.action not in _EXECUTE_ACTIONS:
            return
        if self.action == "execute":
            _validate_tool_post_scope(request)
        if "HTTP_X_ASYNC_TASK" in request.META and ExecutionProtocol.blocks_framework_async(
            request.data, uid=self.kwargs.get("uid") if self.action == "execute" else None
        ):
            raise ValidationError(gettext("工具扩展执行不接受 X-Async-Task 请求头"))

    def get_permissions(self):
        if self.action == "tool_execute_debug":
            return [
                AnyOfPermissions(
                    IAMPermission(actions=[ActionEnum.MANAGE_PLATFORM]),
                    ActionPermission(actions=[ActionEnum.MANAGE_SCENE]),
                )
            ]
        if self.action in ["sql_analyse_with_tool"]:
            return [UseToolPermission(get_instance_id=self.get_tool_uid)]
        if self.action in ["execute"]:
            return [
                AnyOfPermissions(
                    CallerContextPermission(CurrentType.TOOL.value, self.get_tool_uid),
                    UseToolPermission(),
                )
            ]
        if self.action in ["enum_mapping_by_collection_keys", "enum_mapping_by_collection"]:
            # 集合入口（无 pk_field）：普通权限与下钻权限共用 body 中的 related_object_id，
            # 与资源层 validated_request_data 同源。
            # UseToolPermission 必须显式传 get_instance_id：否则会回退到
            # view.kwargs[lookup_field]，而集合路由无 pk_field，将抛 AssertionError。
            return [
                AnyOfPermissions(
                    CallerContextPermission(CurrentType.TOOL.value, self.get_tool_uid_by_related_object),
                    UseToolPermission(get_instance_id=self.get_tool_uid_by_related_object),
                )
            ]
        if self.action == "input_variable_candidates":
            # 集合入口（无 pk_field）：普通权限与下钻权限共用 body 中的 uid，
            # 与资源层 validated_request_data 同源，避免鉴权对象与取数对象分离
            return [
                AnyOfPermissions(
                    CallerContextPermission(CurrentType.TOOL.value, self.get_tool_uid_from_body),
                    UseToolPermission(get_instance_id=self.get_tool_uid_from_body),
                )
            ]
        return []

    def get_tool_uid(self):
        """工具详情类接口优先从请求上下文中的路由主键读取 uid。

        仅用于带 pk_field 的详情路由（execute / sql_analyse_with_tool 等）：
        bk_resource 会把路由主键注入 request_data 覆盖 body，
        因此 path 与资源层 validated_request_data 同源。
        """
        return get_value_by_request_or_path(self.request, "uid")

    def get_tool_uid_from_body(self):
        """集合类接口（无 pk_field）的目标工具：只认请求体。

        资源层读取的是 validated_request_data（来自请求体），
        视图层若按 query 优先取值，会出现「鉴权对象与取数对象不同」：
        攻击者在 query 传有权限的工具、在 body 传目标工具即可越权。
        因此集合入口的普通权限、下钻权限与资源层必须共用这一份 body 值。
        """
        return (getattr(self.request, "data", None) or {}).get("uid")

    def get_tool_uid_by_related_object(self):
        """枚举集合类接口无路由主键，目标工具由请求体的 related_object_id 指定。

        只认请求体：与资源层读取同一数据源，避免 query/body 分离导致
        鉴权对象与实际取数对象不一致。
        """
        return (getattr(self.request, "data", None) or {}).get("related_object_id")

    resource_routes = [
        ResourceRoute(
            "POST",
            resource.tool.get_tool_enum_mapping_by_collection_keys,
            endpoint="enum_mapping_by_collection_keys",
        ),
        ResourceRoute("POST", resource.tool.get_tool_enum_mapping_by_collection, endpoint="enum_mapping_by_collection"),
        ResourceRoute("GET", resource.tool.list_tool_tags, endpoint="tags"),
        ResourceRoute("GET", resource.tool.list_tool),
        ResourceRoute("POST", resource.tool.web_execute_tool, endpoint="execute", pk_field="uid"),
        ResourceRoute("GET", resource.tool.list_tool_all, endpoint="all"),
        ResourceRoute("GET", resource.tool.get_tool_detail, pk_field="uid"),
        ResourceRoute("POST", resource.tool.sql_analyse, endpoint="sql_analyse"),
        ResourceRoute("POST", resource.tool.sql_analyse_with_tool, endpoint="sql_analyse_with_tool", pk_field="uid"),
        ResourceRoute("POST", resource.tool.user_query_table_auth_check, endpoint="user_query_table_auth_check"),
        ResourceRoute("POST", resource.tool.tool_execute_debug, endpoint="tool_execute_debug"),
        ResourceRoute("PUT", resource.tool.favorite_tool, pk_field="uid", endpoint="favorite"),
        ResourceRoute("POST", resource.tool.record_tool_recent_usage, pk_field="uid", endpoint="recent_usage"),
        ResourceRoute(
            "POST",
            resource.tool.get_tool_input_variable_candidates,
            endpoint="input_variable_candidates",
        ),
    ]


class ToolExecutionContractViewSet(ResourceViewSet):
    """新入口沿用登录态，并通过同步 HTTP 请求返回领域状态。"""

    schema = ToolExecutionAutoSchema()
    execution_contract_actions = {"list", "retrieve", "query"}

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        if request.method == "POST" and "data_source_uid" not in request.data:
            _validate_tool_post_scope(request)
        if "HTTP_X_ASYNC_TASK" in request.META:
            raise ValidationError(gettext("该接口不接受 X-Async-Task 请求头"))


class ToolExecutionPagination(CustomPageNumberPagination):
    page_size = 10

    def get_paginated_response_schema(self, schema):
        return {
            "type": "object",
            "required": ["page", "num_pages", "total", "results"],
            "properties": {
                "page": {"type": "integer", "minimum": 1},
                "num_pages": {"type": "integer", "minimum": 1},
                "total": {"type": "integer", "minimum": 0},
                "results": schema,
            },
        }


class ToolExecutionViewSet(ToolExecutionContractViewSet):
    lookup_field = "execution_id"
    pagination_class = ToolExecutionPagination
    resource_routes = [
        ResourceRoute("GET", resource.tool.list_tool_executions, enable_paginate=True),
        ResourceRoute("GET", resource.tool.get_tool_execution, pk_field="execution_id"),
    ]

    def get_paginated_response(self, data):
        return super().get_paginated_response(ListToolExecutions().serialize_page(data))


class ToolExecutionAttachmentViewSet(ToolExecutionContractViewSet):
    lookup_field = "attachment_id"
    resource_routes = [
        ResourceRoute("GET", resource.tool.download_tool_execution_attachment, pk_field="attachment_id"),
    ]

    def perform_content_negotiation(self, request, force=False):
        """文件由 FileResponse 定义媒体类型，普通错误使用默认 JSON renderer。"""
        return super().perform_content_negotiation(request, force=True)


class ToolDataSourceViewSet(ToolExecutionContractViewSet):
    resource_routes = [
        ResourceRoute("GET", resource.tool.list_tool_data_sources),
        ResourceRoute("POST", resource.tool.query_tool_data_source, endpoint="query"),
    ]


class ToolAPIGWViewSet(ToolExecuteContactMixin, APIGWViewSet):
    """
    Execute Tool APIGW
    """

    resource_routes = [
        ResourceRoute("POST", resource.tool.execute_tool_apigw, endpoint="execute", pk_field="uid"),
        ResourceRoute("GET", resource.tool.get_tool_detail_by_name_apigw, endpoint="detail_by_name"),
    ]


class MCPUserToolViewSet(ToolExecuteContactMixin, UserAPIGWViewSet):
    """供 MCP 调用的工具用户态接口。"""

    lookup_field = "uid"

    def get_tool_uid_by_name(self):
        tool = (
            Tool.all_latest_tools()
            .filter(
                namespace=get_value_by_request_or_path(self.request, "namespace"),
                name=get_value_by_request(self.request, "name"),
            )
            .first()
        )
        if tool is None:
            raise ToolDoesNotExist()
        return tool.uid

    def get_tool_uid(self):
        """MCP 执行接口从路由主键读取工具 uid。"""
        return get_value_by_request_or_path(self.request, "uid")

    def get_permissions(self):
        permissions = super().get_permissions()
        if self.action == "execute":
            permissions.append(
                AnyOfPermissions(
                    CallerContextPermission(CurrentType.TOOL.value, self.get_tool_uid),
                    UseToolPermission(),
                )
            )
        elif self.action == "detail_by_name":
            permissions.append(UseToolPermission(get_instance_id=self.get_tool_uid_by_name))
        return permissions

    resource_routes = [
        ResourceRoute("POST", resource.tool.mcp_execute_tool, endpoint="execute", pk_field="uid"),
        ResourceRoute("GET", resource.tool.get_mcp_tool_detail_by_name, endpoint="detail_by_name"),
    ]


# ==================== 场景工具管理 ====================


class PlatformSceneToolViewSet(ResourceViewSet):
    """
    平台级场景工具增删改 ViewSet（SaaS 管理员）

    POST   /api/v1/tool/platform/                创建平台级工具
    PUT    /api/v1/tool/platform/{uid}/          编辑平台级工具
    DELETE /api/v1/tool/platform/{uid}/          删除平台级工具
    POST   /api/v1/tool/platform/{uid}/publish/  上架/下架
    """

    def get_permissions(self):
        return [IAMPermission(actions=[ActionEnum.MANAGE_PLATFORM])]

    resource_routes = [
        ResourceRoute("POST", resource.tool.create_platform_scene_tool),
        ResourceRoute("PUT", resource.tool.update_platform_scene_tool, pk_field="uid"),
        ResourceRoute("DELETE", resource.tool.delete_platform_scene_tool, pk_field="uid"),
        ResourceRoute("POST", resource.tool.publish_platform_scene_tool, endpoint="publish", pk_field="uid"),
    ]


class SceneScopeToolViewSet(ResourceViewSet):
    """
    场景级工具增删改 ViewSet（场景管理员）

    POST   /api/v1/tool/scene/                  创建场景级工具
    PUT    /api/v1/tool/scene/{uid}/            编辑场景级工具
    DELETE /api/v1/tool/scene/{uid}/            删除场景级工具
    POST   /api/v1/tool/scene/{uid}/publish/    上架/下架
    """

    lookup_field = "uid"
    resource_bound_actions = {"update", "destroy", "publish"}

    def get_scene_id(self):
        return get_request_permission_value(self.request, "scene_id")

    def get_scene_id_from_tool(self):
        """通过工具绑定关系反查场景，避免详情接口信任可伪造的请求 scene_id。"""
        from django.shortcuts import get_object_or_404

        from services.web.scene.constants import (
            BindingType,
            ResourceVisibilityType,
            SceneStatus,
        )
        from services.web.scene.models import ResourceBinding

        uid = self.kwargs.get("uid")
        if not uid:
            raise ValidationError(message=gettext("无法获取工具UID"))

        binding = get_object_or_404(
            ResourceBinding,
            resource_type=ResourceVisibilityType.TOOL,
            resource_id=uid,
            binding_type=BindingType.SCENE_BINDING,
        )
        binding_scene = binding.binding_scenes.filter(
            scene__is_deleted=False,
            scene__status=SceneStatus.ENABLED,
        ).first()
        if not binding_scene:
            raise ValidationError(message=gettext("无法获取场景ID"))
        validate_request_permission_targets(self.request, uid=uid, scene_id=binding_scene.scene_id)
        return str(binding_scene.scene_id)

    def get_permissions(self):
        get_instance_id = (
            self.get_scene_id_from_tool if self.action in self.resource_bound_actions else self.get_scene_id
        )
        return [
            InstanceActionPermission(
                actions=[ActionEnum.MANAGE_SCENE],
                resource_meta=ResourceEnum.SCENE,
                get_instance_id=get_instance_id,
            )
        ]

    resource_routes = [
        ResourceRoute("POST", resource.tool.create_scene_scope_tool),
        ResourceRoute("PUT", resource.tool.update_scene_scope_tool, pk_field="uid"),
        ResourceRoute("DELETE", resource.tool.delete_scene_scope_tool, pk_field="uid"),
        ResourceRoute("POST", resource.tool.publish_scene_scope_tool, endpoint="publish", pk_field="uid"),
    ]
