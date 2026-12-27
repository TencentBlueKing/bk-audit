# -*- coding: utf-8 -*-
"""
TencentBlueKing is pleased to support the open source community by making
蓝鲸智云 - 审计中心 (BlueKing - Audit Center) available.
Copyright (C) 2023 THL A29 Limited,
a Tencent company. All rights reserved.
Licensed under the MIT License (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at http://opensource.org/licenses/MIT
Unless required by applicable law or agreed to in writing,
software distributed under the License is distributed on
an "AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND,
either express or implied. See the License for the
specific language governing permissions and limitations under the License.
We undertake not to change the open source license (MIT license) applicable
to the current version of the project delivered to anyone in the future.
"""

from collections import defaultdict
from typing import Any, Literal

from django.db import connection
from django.db.models import F, Window
from django.db.models.functions import RowNumber
from pydantic import BaseModel, Field, StrictBool

from services.web.risk.constants import BkSecTicketStatus, RiskDisplayStatus, RiskLabel
from services.web.risk.handlers.ticket import (
    TICKET_NODE_ACTION_LABELS,
    RiskExperienceRecord,
    extract_ticket_node_summary,
)
from services.web.risk.mcp_tools.base import (
    RiskBatchRequest,
    RiskBatchResponse,
    decode_event_evidence,
    load_strategies,
    project_event_data,
    project_event_evidence,
)
from services.web.risk.mcp_tools.contexts import (
    GetRiskStrategyContextsRequest,
    GetRiskStrategyContextsResponse,
    get_risk_strategy_contexts,
)
from services.web.risk.mcp_tools.reports import (
    GetRiskReportsRequest,
    GetRiskReportsResponse,
    ReportSummary,
    get_risk_reports,
    load_reports,
)
from services.web.risk.mcp_tools.search_common import risk_facts
from services.web.risk.models import Risk, RiskExperience, TicketNode
from services.web.scene.models import Scene
from services.web.strategy_v2.constants import RiskLevel
from services.web.strategy_v2.models import StrategyTag

__all__ = [
    "GetRiskDetailsRequest",
    "GetRiskDetailsResponse",
    "get_risk_details",
    "GetRiskReportsRequest",
    "GetRiskReportsResponse",
    "get_risk_reports",
    "GetRiskStrategyContextsRequest",
    "GetRiskStrategyContextsResponse",
    "get_risk_strategy_contexts",
]


class GetRiskDetailsRequest(RiskBatchRequest):
    event_data_mode: Literal["strategy_display", "all", "none"] = Field(
        "strategy_display", description="strategy_display 按策略展示字段，all 全部字段，none 省略数据和证据"
    )
    max_field_length: int = Field(2000, strict=True, ge=0, description="事件内容、数据及证据单字段字符上限，0 不截断")
    include_ticket_history: StrictBool = Field(True, description="是否包含流转时间线")
    ticket_history_limit: int = Field(20, strict=True, ge=0, description="每条风险最近的流转节点数，按时间正序展示，0 返回全部")
    include_experiences: StrictBool = Field(True, description="是否包含处理经验")
    include_report_outline: StrictBool = Field(True, description="是否包含报告标题大纲")


class HistoryItem(BaseModel):
    action: str
    action_label: str
    operator: str
    current_operator: list[str]
    time: str
    status: str
    summary: dict[str, Any] = Field(description="按动作提取处理说明、转单人员或审批结论")


class ExperienceItem(BaseModel):
    content: str
    created_by: str | None
    created_at: str
    updated_at: str | None


class RiskTag(BaseModel):
    tag_id: int
    tag_name: str


class RiskDetail(BaseModel):
    risk_id: str
    title: str | None
    risk_level: RiskLevel | None
    risk_level_label: str | None
    status: RiskDisplayStatus
    status_label: str
    risk_label: RiskLabel | None
    risk_label_name: str | None
    bksec_ticket_status: BkSecTicketStatus
    bksec_ticket_status_label: str
    strategy_id: int
    strategy_name: str | None
    strategy_available: bool = Field(description="是否有可展示的风险策略摘要")
    strategy_deleted: bool
    strategy_rule_id: int | None
    scene_id: int | None
    scene_name: str | None
    tags: list[RiskTag]
    event_time: str
    event_end_time: str | None
    last_operate_time: str | None
    operator: list[str]
    current_operator: list[str]
    notice_users: list[str]
    confirmer: list[str]
    raw_event_id: str
    event_source: str | None
    event_type: list[str] | str
    event_content: str | None
    risk_hazard: str | None
    risk_guidance: str | None
    event_data: dict[str, Any]
    event_evidence: list[Any] | dict[str, Any] | str | None
    truncated_fields: list[str] = Field(description="截断的事件字段路径，证据数组下标从 0 开始")
    ticket_history: list[HistoryItem]
    ticket_history_truncated: bool
    experiences: list[ExperienceItem]
    has_report: bool
    report_summary: ReportSummary


class GetRiskDetailsResponse(RiskBatchResponse):
    items: list[RiskDetail]


def _load_history(ids: list[str], limit: int) -> dict:
    nodes = (
        TicketNode.objects.filter(risk_id__in=ids, is_test=False)
        .exclude(action=RiskExperienceRecord.__name__)
        .order_by("risk_id", "-timestamp", "-id")
    )
    # 多取一条判断截断；旧版数据库不支持窗口函数时按流读取，避免将全部节点整包载入内存。
    if limit and connection.features.supports_over_clause:
        nodes = nodes.annotate(
            position=Window(RowNumber(), partition_by=[F("risk_id")], order_by=[F("timestamp").desc(), F("id").desc()])
        ).filter(position__lte=limit + 1)
    history = defaultdict(list)
    for node in nodes.iterator():
        items = history[node.risk_id]
        if limit and len(items) > limit:
            continue
        items.append(
            {
                "action": node.action,
                "action_label": str(TICKET_NODE_ACTION_LABELS.get(node.action, node.action)),
                "operator": node.operator,
                "current_operator": node.current_operator or [],
                "time": node.time,
                "status": node.status,
                "summary": extract_ticket_node_summary(node),
            }
        )
    return history


def _load_experiences(ids: list[str]) -> dict:
    experiences = defaultdict(list)
    for item in RiskExperience.objects.filter(risk_id__in=ids):
        experiences[item.risk_id].append(
            {
                "content": item.content,
                "created_by": item.created_by,
                "created_at": item.created_at.isoformat(),
                "updated_at": item.updated_at.isoformat() if item.updated_at else None,
            }
        )
    return experiences


def _project_event(risk, strategy, params):
    mode, limit = params.event_data_mode, params.max_field_length
    data, fields = project_event_data(risk.event_data, strategy, mode, limit)
    truncated = [f"event_data.{name}" for name in fields]

    evidence, paths = project_event_evidence(
        decode_event_evidence(risk.event_evidence or None) if mode != "none" else None, strategy, mode, limit
    )
    truncated.extend(paths)
    content = risk.event_content
    if content and limit and len(content) > limit:
        truncated.append("event_content")
        content = content[:limit]
    return {"event_content": content, "event_data": data, "event_evidence": evidence, "truncated_fields": truncated}


def get_risk_details(params: GetRiskDetailsRequest, risks: list[Risk]) -> dict:
    ids = [risk.risk_id for risk in risks]
    strategies = load_strategies(risks)
    scenes = dict(Scene.objects.filter(pk__in={r.scene_id for r in risks}).values_list("pk", "name"))
    tags = defaultdict(list)
    for row in StrategyTag.objects.filter(strategy_id__in=strategies).select_related("tag").order_by("tag_id"):
        tags[row.strategy_id].append({"tag_id": row.tag_id, "tag_name": row.tag.tag_name})
    limit = params.ticket_history_limit
    history = _load_history(ids, limit) if params.include_ticket_history else {}
    experiences = _load_experiences(ids) if params.include_experiences else {}
    reports = load_reports(risks, params.include_report_outline)
    items = []
    for risk in risks:
        strategy = strategies.get(risk.strategy_id)
        nodes = history.get(risk.risk_id, [])
        report = reports[risk.risk_id]
        items.append(
            {
                **risk_facts(risk, strategy, scenes.get(risk.scene_id)),
                "strategy_available": bool(strategy and not strategy.is_deleted),
                "strategy_deleted": bool(strategy and strategy.is_deleted),
                "strategy_rule_id": risk.strategy_rule_id,
                "tags": tags.get(risk.strategy_id, []),
                "confirmer": risk.confirmer or [],
                "raw_event_id": risk.raw_event_id,
                "event_source": risk.event_source,
                "event_type": risk.event_type or [],
                "risk_hazard": risk.risk_hazard,
                "risk_guidance": risk.risk_guidance,
                **_project_event(risk, strategy, params),
                "ticket_history": nodes[: limit or None][::-1],
                "ticket_history_truncated": bool(limit and len(nodes) > limit),
                "experiences": experiences.get(risk.risk_id, []),
                "has_report": report["has_report"],
                "report_summary": report,
            }
        )
    return {"items": items}
