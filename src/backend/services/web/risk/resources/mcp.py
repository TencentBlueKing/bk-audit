"""风险只读工具。列表按产品视图过滤，按 ID 读取时合并 IAM 与本地票据权限。"""

import logging

from pydantic import ValidationError as ModelError
from pydantic_core import PydanticSerializationError
from rest_framework.exceptions import ValidationError

from apps.permission.handlers.actions import ActionEnum
from core.exceptions import PermissionException
from core.mcp.base import (
    MCPRequestSerializer,
    MCPResponseSerializer,
    check_response_size,
)
from core.models import get_request_username
from services.web.query.ai_assistant.log_tools.errors import has_timeout_in_chain
from services.web.risk.mcp_tools import (
    contexts,
    details,
    events,
    overview,
    reports,
    search,
)
from services.web.risk.mcp_tools.base import RiskBatchRequest, authorized_risks
from services.web.risk.mcp_tools.exceptions import (
    InvalidRiskQuery,
    RiskNotAccessible,
    RiskQueryFailed,
    RiskQueryTimeout,
    RiskResponseTooLarge,
    RiskToolError,
)
from services.web.risk.resources.risk import RiskMeta

logger = logging.getLogger(__name__)


class RiskRequestSerializer(MCPRequestSerializer):
    invalid_request = InvalidRiskQuery


# 按 ID 查询先集中鉴权，只把可见风险传给工具。概览和列表按视图授权，需要保留个人分派的风险。
class RiskTool(RiskMeta):
    audit_action = ActionEnum.LIST_RISK
    load_snapshots = False

    def perform_request(self, validated_request_data):
        params = validated_request_data["params"]
        username = get_request_username()
        if not username:
            raise RiskNotAccessible()
        try:
            if isinstance(params, RiskBatchRequest):
                risks, missing = authorized_risks(params.risk_ids, username, load_snapshots=self.load_snapshots)
                # 单查统一报不可访问，批量保留可见结果，缺失列表不区分不存在和无权访问。
                if not risks and len(params.risk_ids) == 1:
                    raise RiskNotAccessible()
                data = self.query(params, risks)
                data.update(
                    missing_or_unauthorized_risk_ids=missing,
                    requested_count=len(params.risk_ids),
                    returned_count=len(risks),
                )
            else:
                data = self.query(params, username)
        except (RiskToolError, PermissionException):
            raise
        except (ValueError, ValidationError) as exc:
            raise InvalidRiskQuery() from exc
        except Exception as exc:
            if has_timeout_in_chain(exc) or getattr(exc, "status_code", None) in (408, 504):
                raise RiskQueryTimeout() from exc
            logger.exception("风险 MCP 查询失败，工具 %s", self.__class__.__name__)
            raise RiskQueryFailed() from exc
        return data

    def validate_response_data(self, response_data):
        try:
            data = super().validate_response_data(response_data)
        except (ModelError, PydanticSerializationError) as exc:
            raise RiskQueryFailed() from exc
        check_response_size(data, RiskResponseTooLarge)
        return data


class MCPGetRiskOverview(RiskTool):
    """按首次发现时间统计可见风险总数，未传起止时间时默认近 6 个月，起点含、终点不含。
    默认同时返回全部风险和四个个人视图计数，仅查当前视图可传 include_view_counts=false。
    按需探索策略事件字段，查询列表时可复用 applied_filters 中的实际范围。"""

    name = "MCP 风险概览"
    query = staticmethod(overview.get_risk_overview)

    class RequestSerializer(RiskRequestSerializer):
        model = overview.GetRiskOverviewRequest

    class ResponseSerializer(MCPResponseSerializer):
        model = overview.GetRiskOverviewResponse


class MCPListRisks(RiskTool):
    """按视图、场景、策略、人员和事件检索可见风险。同字段多值为或，跨字段为且。可用 fields 精简结果，按 returned_fields 解释实际返回列。"""

    name = "MCP 风险列表"
    query = staticmethod(search.list_risks)

    class RequestSerializer(RiskRequestSerializer):
        model = search.ListRisksRequest

    class ResponseSerializer(MCPResponseSerializer):
        model = search.ListRisksResponse


class MCPGetRiskDetails(RiskTool):
    """批量获取可查看风险的事实、策略展示数据、流转时间线、经验和报告状态及字符总长。单查不可访问的风险返回 404，批量汇总缺失或无权访问的 ID。"""

    name = "MCP 风险详情"
    load_snapshots = True
    query = staticmethod(details.get_risk_details)

    class RequestSerializer(RiskRequestSerializer):
        model = details.GetRiskDetailsRequest

    class ResponseSerializer(MCPResponseSerializer):
        model = details.GetRiskDetailsResponse


class MCPGetRiskReports(RiskTool):
    """按字符偏移读取已有风险报告原文，按每份报告的 next_offset 续读，limit 为 0 时读至末尾，不触发报告生成。"""

    name = "MCP 风险报告"
    query = staticmethod(reports.get_risk_reports)

    class RequestSerializer(RiskRequestSerializer):
        model = reports.GetRiskReportsRequest

    class ResponseSerializer(MCPResponseSerializer):
        model = reports.GetRiskReportsResponse


class MCPListRiskEvents(RiskTool):
    """查看授权风险的关联事件，默认按各风险的起止时间检索，每条风险独立分页。事件数据可按策略展示或指定字段返回。"""

    name = "MCP 风险关联事件"
    query = staticmethod(events.list_risk_events)

    class RequestSerializer(RiskRequestSerializer):
        model = events.ListRiskEventsRequest

    class ResponseSerializer(MCPResponseSerializer):
        model = events.ListRiskEventsResponse


class MCPGetRiskStrategyContexts(RiskTool):
    """按风险 ID 查询风险页的策略摘要、字段释义和工具绑定。通过 risk_strategy_map 对照策略与场景。场景可见的工具可在风险详情页按权限查询，本工具不执行下钻。"""

    name = "MCP 风险策略上下文"
    query = staticmethod(contexts.get_risk_strategy_contexts)

    class RequestSerializer(RiskRequestSerializer):
        model = contexts.GetRiskStrategyContextsRequest

    class ResponseSerializer(MCPResponseSerializer):
        model = contexts.GetRiskStrategyContextsResponse
