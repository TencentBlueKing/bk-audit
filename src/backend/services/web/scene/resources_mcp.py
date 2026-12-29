# -*- coding: utf-8 -*-
"""audit-meta 场景只读资源。"""

from bk_resource import Resource
from django.utils.translation import gettext_lazy

from core.mcp.base import (
    MCPRequestSerializer,
    MCPResponseSerializer,
    check_response_size,
)
from core.models import get_request_username
from services.web.scene.exceptions import MCPSceneResponseTooLarge
from services.web.scene.mcp_tools.schemas import (
    GetAuditSceneDetailsRequest,
    GetAuditSceneDetailsResponse,
    ListAuditScenesRequest,
    ListAuditScenesResponse,
)
from services.web.scene.mcp_tools.services import get_scene_details, list_scenes


class MCPListAuditScenes(Resource):
    """分页列出当前用户可见的启用审计场景，包括零风险场景。可按名称或描述筛选，按场景 ID 倒序。
    返回的 scene_id 可用于查询场景详情或筛选风险。活跃风险按场景绑定的有效策略统计。
    """

    name = gettext_lazy("MCP 审计场景列表")

    class RequestSerializer(MCPRequestSerializer):
        model = ListAuditScenesRequest

    class ResponseSerializer(MCPResponseSerializer):
        model = ListAuditScenesResponse

    def perform_request(self, validated_request_data):
        data = list_scenes(get_request_username(), validated_request_data["params"]).model_dump(mode="json")
        check_response_size(data, MCPSceneResponseTooLarge)
        return data


class MCPGetAuditSceneDetails(Resource):
    """按一个或多个场景 ID 获取关联系统、数据表、有效策略和成员概况，按需展开使用者名单。
    单查不可访问的场景返回 404，批量查询通过 missing_or_unauthorized_scene_ids 汇总不可访问的场景。
    """

    name = gettext_lazy("MCP 审计场景详情")

    class RequestSerializer(MCPRequestSerializer):
        model = GetAuditSceneDetailsRequest

    class ResponseSerializer(MCPResponseSerializer):
        model = GetAuditSceneDetailsResponse

    def perform_request(self, validated_request_data):
        data = get_scene_details(get_request_username(), validated_request_data["params"]).model_dump(mode="json")
        check_response_size(data, MCPSceneResponseTooLarge)
        return data
