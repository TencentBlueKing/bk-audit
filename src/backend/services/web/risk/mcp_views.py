# -*- coding: utf-8 -*-
from bk_resource import resource
from bk_resource.viewsets import ResourceRoute
from rest_framework.parsers import JSONParser

from apps.permission.handlers.actions import ActionEnum
from apps.permission.handlers.resource_types import ResourceEnum
from core.mcp.base import reject_body_namespace
from core.utils.spectacular import MCPToolAutoSchema
from core.view_sets import UserAPIGWViewSet
from services.web.query.utils.es_search import reject_es_target_query_params
from services.web.risk.mcp_tools.overview import risk_schema_definitions
from services.web.risk.permissions import RiskViewPermission
from services.web.risk.resources import mcp


class MCPUserRiskViewSet(UserAPIGWViewSet):
    """供 MCP 调用的风险用户态接口。"""

    lookup_field = "risk_id"

    def get_permissions(self):
        permissions = super().get_permissions()
        if self.action in {"retrieve", "strategy_info"}:
            permissions.append(
                RiskViewPermission(
                    actions=[ActionEnum.LIST_RISK],
                    resource_meta=ResourceEnum.RISK,
                    lookup_field="risk_id",
                )
            )
        return permissions

    resource_routes = [
        ResourceRoute("GET", resource.risk.retrieve_risk_apigw, pk_field="risk_id"),
        ResourceRoute(
            "GET",
            resource.risk.retrieve_risk_strategy_info_apigw,
            pk_field="risk_id",
            endpoint="strategy_info",
        ),
    ]


class MCPUserEventViewSet(UserAPIGWViewSet):
    """供 MCP 调用的事件用户态接口。"""

    def get_permissions(self):
        return [
            *super().get_permissions(),
            RiskViewPermission(
                actions=[ActionEnum.LIST_RISK],
                resource_meta=ResourceEnum.RISK,
                get_instance_id=lambda: self.request.query_params.get("risk_id"),
            ),
        ]

    resource_routes = [ResourceRoute("GET", resource.risk.list_event_apigw, decorators=[reject_es_target_query_params])]


class MCPUserAnalyseReportViewSet(UserAPIGWViewSet):
    """供 MCP 调用的报告关联风险用户态接口。"""

    lookup_field = "report_id"
    resource_routes = [
        ResourceRoute(
            "POST",
            resource.risk.mcp_list_analyse_report_risk,
            pk_field="report_id",
            endpoint="risks",
        )
    ]


_RISK_TOOLS = {
    "overview": ("mcp_get_risk_overview", mcp.MCPGetRiskOverview),
    "list_risks": ("mcp_list_risks", mcp.MCPListRisks),
    "details": ("mcp_get_risk_details", mcp.MCPGetRiskDetails),
    "reports": ("mcp_get_risk_reports", mcp.MCPGetRiskReports),
    "events": ("mcp_list_risk_events", mcp.MCPListRiskEvents),
    "strategy_contexts": ("mcp_get_risk_strategy_contexts", mcp.MCPGetRiskStrategyContexts),
}


class MCPRiskAutoSchema(MCPToolAutoSchema):
    _JSON_ONLY = True
    _EXCLUDE_UNSET = True
    _ENUM_DESCRIPTIONS = risk_schema_definitions()
    _ENUM_DESCRIPTIONS.update(
        {
            "statuses": _ENUM_DESCRIPTIONS["status"],
            "risk_levels": _ENUM_DESCRIPTIONS["risk_level"],
            "risk_labels": _ENUM_DESCRIPTIONS["risk_label"],
            "bksec_ticket_statuses": _ENUM_DESCRIPTIONS["bksec_ticket_status"],
            "event_data_mode": {"strategy_display": "按策略展示", "all": "全部字段", "none": "不返回事件数据", "custom": "仅指定字段"},
        }
    )
    _OPERATION_IDS = {endpoint: name for endpoint, (name, _) in _RISK_TOOLS.items()}
    _PYDANTIC_MODELS = {
        endpoint: (tool.RequestSerializer.model, tool.ResponseSerializer.model)
        for endpoint, (_, tool) in _RISK_TOOLS.items()
    }
    _ERROR_STATUS_CODES = (400, 403, 404, 413, 502, 504)
    _ERROR_CODE_DESCRIPTION = (
        "2928001 参数或筛选条件不合法，2928002 风险不存在或无权访问，2928003 响应过大，" "2928004 查询超时，2928005 查询服务异常。权限错误沿用平台错误码。"
    )


class MCPRiskAnalysisViewSet(UserAPIGWViewSet):
    """audit-risk 的只读分析入口，与既有报告工具路由隔离。"""

    parser_classes = [JSONParser]
    schema = MCPRiskAutoSchema()
    resource_routes = [
        ResourceRoute("POST", tool, endpoint=endpoint, decorators=[reject_body_namespace])
        for endpoint, (_, tool) in _RISK_TOOLS.items()
    ]
