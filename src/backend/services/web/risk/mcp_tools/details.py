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
from services.web.risk.mcp_tools.reports import ReportSummary, load_reports
from services.web.risk.mcp_tools.search_common import RiskTag, risk_facts
from services.web.risk.models import Risk, RiskExperience, TicketNode
from services.web.scene.models import Scene
from services.web.strategy_v2.constants import RiskLevel
from services.web.strategy_v2.models import StrategyTag


class GetRiskDetailsRequest(RiskBatchRequest):
    event_data_mode: Literal["strategy_display", "all", "none"] = Field(
        "strategy_display", description="strategy_display 按策略展示字段，all 全部字段，none 省略数据和证据"
    )
    max_field_length: int = Field(2000, strict=True, ge=0, description="事件内容、数据及证据单字段字符上限，0 不截断")
    include_ticket_history: StrictBool = Field(True, description="是否包含流转时间线")
    ticket_history_limit: int = Field(20, strict=True, ge=0, description="每条风险最近的流转节点数，按时间正序展示，0 返回全部")
    include_experiences: StrictBool = Field(True, description="是否包含处理经验")
    include_report_outline: StrictBool = Field(False, description="已弃用。仅兼容旧 Markdown 标题大纲")


class HistoryItem(BaseModel):
    action: str = Field(description="流转动作标识")
    action_label: str = Field(description="流转动作显示名")
    operator: str = Field(description="执行该动作的人")
    current_operator: list[str] = Field(description="该流转节点记录的处理人")
    time: str = Field(description="动作发生时间")
    status: str = Field(description="该流转节点的状态")
    summary: dict[str, Any] = Field(description="按动作提取处理说明、转单人员或审批结论")


class ExperienceItem(BaseModel):
    content: str = Field(description="处理经验正文")
    created_by: str | None = Field(description="经验记录创建人")
    created_at: str = Field(description="经验记录创建时间")
    updated_at: str | None = Field(description="经验记录最近更新时间")


class RiskDetail(BaseModel):
    risk_id: str = Field(description="风险唯一标识，可用于查询详情、事件和已有报告")
    title: str | None = Field(description="风险标题")
    risk_level: RiskLevel | None = Field(description="风险记录中的等级，未定级或无法识别时为空")
    risk_level_label: str | None = Field(description="风险等级显示名")
    status: RiskDisplayStatus = Field(description="风险在页面上的展示状态")
    status_label: str = Field(description="风险展示状态的名称")
    risk_label: RiskLabel | None = Field(description="风险标记编码")
    risk_label_name: str | None = Field(description="风险标记名称")
    bksec_ticket_status: BkSecTicketStatus = Field(description="安全工单状态，独立于风险展示状态")
    bksec_ticket_status_label: str = Field(description="安全工单状态显示名")
    strategy_id: int = Field(description="发现风险的策略 ID")
    strategy_name: str | None = Field(description="策略名称，风险关联策略已删除或缺失时为空")
    strategy_available: bool = Field(description="是否有可展示的风险策略摘要")
    strategy_deleted: bool = Field(description="关联策略是否已标记删除，找不到策略时为 false")
    strategy_rule_id: int | None = Field(description="风险记录的发现规则 ID，历史记录可能为空，不用于筛选关联事件")
    scene_id: int | None = Field(description="风险记录的归属场景 ID，历史风险可能为空")
    scene_name: str | None = Field(description="归属场景名称，场景缺失时为空")
    tags: list[RiskTag] = Field(description="关联策略的标签，独立于风险标记 risk_label")
    event_time: str = Field(description="首次发现风险的时间")
    event_end_time: str | None = Field(description="末次命中时间，历史风险可能为空")
    last_operate_time: str | None = Field(description="最近一次风险处置时间")
    operator: list[str] = Field(description="事件责任人")
    current_operator: list[str] = Field(description="当前风险处理人")
    notice_users: list[str] = Field(description="风险通知对象")
    confirmer: list[str] = Field(description="风险确认人")
    raw_event_id: str = Field(description="原始事件标识，可能跨风险复用，不能单独用于判断归属")
    event_source: str | None = Field(description="事件来源")
    event_type: list[str] | str = Field(description="事件类型，兼容历史单值和多值")
    event_content: str | None = Field(description="风险快照中的事件正文")
    risk_hazard: str | None = Field(description="风险记录中保存的危害说明")
    risk_guidance: str | None = Field(description="风险记录中保存的处置建议")
    event_data: dict[str, Any] = Field(description="风险快照中按 event_data_mode 选取的扩展字段")
    event_evidence: list[Any] | dict[str, Any] | str | None = Field(description="按证据字段配置及请求模式返回的内容，兼容文本、对象和数组")
    truncated_fields: list[str] = Field(description="截断的事件字段路径，证据数组下标从 0 开始")
    ticket_history: list[HistoryItem] = Field(description="最近的非测试流转记录，按时间正序展示，经验记录单列")
    ticket_history_truncated: bool = Field(description="请求流转历史时是否还有更早的节点未返回，未请求时为 false")
    experiences: list[ExperienceItem] = Field(description="已有处理经验，未请求时返回空列表")
    has_report: bool = Field(description="是否已有报告记录")
    report_summary: ReportSummary = Field(description="已有报告的状态和原文字符总长，正文通过报告工具读取")


class GetRiskDetailsResponse(RiskBatchResponse):
    items: list[RiskDetail] = Field(description="按请求顺序返回的可见风险详情")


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
    # 关联数据先按整批 ID 取回。按风险组装时只查内存映射，避免为每条风险重复查询。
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
