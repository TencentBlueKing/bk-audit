# -*- coding: utf-8 -*-
"""audit-meta 场景工具用户态网关入口。"""

from bk_resource.viewsets import ResourceRoute
from rest_framework.parsers import JSONParser

from core.mcp.base import reject_body_namespace
from core.utils.spectacular import MCPToolAutoSchema
from core.view_sets import UserAPIGWViewSet
from services.web.scene.mcp_tools.schemas import (
    GetAuditSceneDetailsRequest,
    GetAuditSceneDetailsResponse,
    ListAuditScenesRequest,
    ListAuditScenesResponse,
)
from services.web.scene.resources_mcp import MCPGetAuditSceneDetails, MCPListAuditScenes


class MCPSceneAutoSchema(MCPToolAutoSchema):
    _JSON_ONLY = True
    _OPERATION_IDS = {"scenes": "mcp_list_audit_scenes", "scene_details": "mcp_get_audit_scene_details"}
    _PYDANTIC_MODELS = {
        "scenes": (ListAuditScenesRequest, ListAuditScenesResponse),
        "scene_details": (GetAuditSceneDetailsRequest, GetAuditSceneDetailsResponse),
    }
    _ERROR_STATUS_CODES = (400, 403, 404, 413)
    _ERROR_CODE_DESCRIPTION = "2927003 目标场景不存在或不可访问；2927004 场景响应过大，请调小分页或减少场景和展开项。"


class MCPUserSceneViewSet(UserAPIGWViewSet):
    parser_classes = [JSONParser]
    schema = MCPSceneAutoSchema()
    resource_routes = [
        ResourceRoute("POST", MCPListAuditScenes, endpoint="scenes", decorators=[reject_body_namespace]),
        ResourceRoute("POST", MCPGetAuditSceneDetails, endpoint="scene_details", decorators=[reject_body_namespace]),
    ]
