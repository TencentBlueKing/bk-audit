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

from django.db.models import Count, Max, Min, Q
from pydantic import BaseModel, Field, StrictBool

from apps.meta.models import Tag
from services.web.risk.constants import (
    BKSEC_TICKET_STATUS_DESCRIPTIONS,
    RISK_DISPLAY_STATUS_DESCRIPTIONS,
    RISK_LABEL_DESCRIPTIONS,
    RISK_VIEW_TYPE_DESCRIPTIONS,
    BkSecTicketStatus,
    RiskDisplayStatus,
    RiskLabel,
    RiskViewType,
    bksec_ticket_status_filter,
)
from services.web.risk.mcp_tools.search_filters import PositiveID, RiskScope, load_view
from services.web.risk.resources.risk import ListEventFieldsByStrategy
from services.web.scene.models import Scene
from services.web.strategy_v2.constants import RiskLevel
from services.web.strategy_v2.models import Strategy


class GetRiskOverviewRequest(RiskScope):
    include_view_counts: StrictBool = Field(default=True, description="同时统计全部风险和四个个人视图")
    top_n: int = Field(default=20, strict=True, ge=0, description="各维度展示的分组数，0 返回全部")
    include_event_fields_for_strategy_ids: list[PositiveID] = Field(
        default_factory=list, description="查询当前范围内指定策略可用的事件检索字段"
    )
    include_schema_definitions: StrictBool = Field(default=True, description="返回视图和状态口径")


class RiskSummary(BaseModel):
    total_risks: int = Field(description="当前视图内符合筛选条件的去重风险数")
    has_report_count: int = Field(description="其中已有报告的风险数")
    earliest_event_time: str | None = Field(description="最早的风险首次发现时间")
    latest_event_time: str | None = Field(description="最晚的风险首次发现时间，不代表最近一次事件发生时间")
    view_counts: dict[str, int] | None = Field(None, description="相同筛选条件下各视图的风险数，视图可重叠，不可直接相加")
    view_counts_note: str | None = Field(None, description="视图计数的授权和重叠口径")
    by_status: dict[str, int] = Field(description="按风险展示状态统计的数量")
    by_risk_level: dict[str, int] = Field(description="按已知风险等级统计的数量，未定级风险另计")
    unclassified_risk_level_count: int = Field(description="等级为空或未匹配已知等级的风险数，与各等级计数相加等于总数")
    by_risk_label: dict[str, int] = Field(description="按风险标记统计的数量")
    by_bksec_ticket_status: dict[str, int] = Field(description="按安全工单状态统计的数量")


class DistributionItem(BaseModel):
    id: int = Field(description="分组对应的场景、策略或标签 ID")
    name: str | None = Field(description="分组名称，关联记录缺失时为空")
    count: int = Field(description="该组内去重后的风险数")


class Distribution(BaseModel):
    total: int = Field(description="应用 top_n 前的分组总数")
    truncated: bool = Field(description="是否有分组因 top_n 限制未返回")
    items: list[DistributionItem] = Field(description="按风险数降序排列的分组，数量相同时按 ID 升序")


class RiskDistributions(BaseModel):
    scenes: Distribution = Field(description="按风险归属场景分组，排除未关联场景的风险")
    strategies: Distribution = Field(description="按发现策略分组")
    tags: Distribution = Field(description="按策略标签分组，同一风险可计入多个标签")
    scene_note: str = Field(description="场景分布与可见场景目录的口径差异")


class StrategyEventField(BaseModel):
    field_name: str = Field(description="字段标识，用于定位原始值")
    display_name: str = Field(description="页面展示的字段名")
    field_type: str | None = Field(description="字段值的数据类型")
    type: str | None = Field(None, description="基本字段为 basic_event_field，同名扩展字段为 event_data_field，筛选时原样传入")


class GetRiskOverviewResponse(BaseModel):
    applied_filters: RiskScope = Field(description="本次统计应用的视图、时间和归属范围")
    summary: RiskSummary = Field(description="当前筛选范围的风险计数和时间分布")
    distributions: RiskDistributions = Field(description="场景、策略和标签的风险分组")
    strategy_event_fields: list[StrategyEventField] | None = Field(None, description="指定策略在当前可见风险范围内可用于事件反查的字段")
    schema_definitions: dict[str, dict[str, str]] | None = Field(None, description="视图、状态、等级和标签的取值说明")


def risk_schema_definitions():
    return {
        name: {item.value: f"{item.label}：{descriptions[item]}" for item in enum}
        for name, enum, descriptions in [
            ("view_type", RiskViewType, RISK_VIEW_TYPE_DESCRIPTIONS),
            ("status", RiskDisplayStatus, RISK_DISPLAY_STATUS_DESCRIPTIONS),
            ("risk_level", RiskLevel, {level: "风险等级" for level in RiskLevel}),
            ("risk_label", RiskLabel, RISK_LABEL_DESCRIPTIONS),
            ("bksec_ticket_status", BkSecTicketStatus, BKSEC_TICKET_STATUS_DESCRIPTIONS),
        ]
    }


def _summary(queryset, params, username):
    groups = {
        "by_status": {status.value: Q(display_status=status) for status in RiskDisplayStatus},
        "by_risk_level": {level.value: Q(risk_level=level) for level in RiskLevel},
        "by_risk_label": {label.value: Q(risk_label=label) for label in RiskLabel},
        "by_bksec_ticket_status": {state.value: bksec_ticket_status_filter(state) for state in BkSecTicketStatus},
    }
    # DISTINCT 子查询只选择计数所需的列，避免将大段事件正文、证据和 JSON 一起物化。
    data = queryset.values(
        "risk_id",
        "has_report",
        "event_time",
        "display_status",
        "risk_level",
        "risk_label",
        "bksec_push_status",
        "bksec_ticket_finished",
    ).aggregate(
        total_risks=Count("risk_id"),
        has_report_count=Count("risk_id", filter=Q(has_report=True)),
        earliest_event_time=Min("event_time"),
        latest_event_time=Max("event_time"),
        **{
            f"{name}_{code}": Count("risk_id", filter=query)
            for name, choices in groups.items()
            for code, query in choices.items()
        },
    )
    for key in ("earliest_event_time", "latest_event_time"):
        if data[key]:
            data[key] = data[key].isoformat()
    for name, choices in groups.items():
        data[name] = {code: data.pop(f"{name}_{code}") for code in choices}
    # 保留产品可筛选的等级枚举，历史快照缺失的等级单独计数。
    data["unclassified_risk_level_count"] = data["total_risks"] - sum(data["by_risk_level"].values())
    if params.include_view_counts:
        data["view_counts"] = {
            view.value: data["total_risks"]
            if view == params.view_type
            else load_view(params, username, view)[1].values("risk_id").count()
            for view in RiskViewType
            if view != RiskViewType.SCENE
        }
        data["view_counts_note"] = "各视图分别应用相同的时间、场景和策略筛选。个人视图含本地分派风险，视图间可能重叠。"
    return data


def _distribution(queryset, key, names, name_field, top_n):
    groups = (
        queryset.filter(**{f"{key}__isnull": False})
        .values(key)
        .annotate(risk_count=Count("risk_id", distinct=True))
        .order_by("-risk_count", key)
    )
    rows = list(groups[:top_n] if top_n else groups)
    total = groups.count() if top_n and len(rows) == top_n else len(rows)
    labels = dict(names.filter(pk__in=[row[key] for row in rows]).values_list("pk", name_field))
    return {
        "items": [{"id": row[key], "name": labels.get(row[key]), "count": row["risk_count"]} for row in rows],
        "total": total,
        "truncated": total > len(rows),
    }


def get_risk_overview(params: GetRiskOverviewRequest, username: str) -> dict:
    _, queryset = load_view(params, username, params.view_type)
    result = {
        "applied_filters": params.model_dump(mode="json", include=set(RiskScope.model_fields)),
        "summary": _summary(queryset, params, username),
        "distributions": {
            "scenes": _distribution(queryset, "scene_id", Scene.objects, "name", params.top_n),
            "strategies": _distribution(queryset, "strategy_id", Strategy.objects, "strategy_name", params.top_n),
            "tags": _distribution(queryset, "strategy__tags__tag_id", Tag.objects, "tag_name", params.top_n),
            "scene_note": "仅含当前范围有风险的场景。查询零风险场景请使用 mcp_list_audit_scenes。",
        },
    }
    if params.include_schema_definitions:
        result["schema_definitions"] = risk_schema_definitions()
    if params.include_event_fields_for_strategy_ids:
        ids = list(
            queryset.filter(strategy_id__in=params.include_event_fields_for_strategy_ids).values_list(
                "strategy_id", flat=True
            )
        )
        # 旧接口传空列表会回退到所有策略，权限过滤为空时直接返回。
        fields = ListEventFieldsByStrategy.list_fields(ids, include_conflicts=True) if ids else []
        # 列表只接收裸字段名，避免将旧配置中的限定名作为可查询字段返回。
        result["strategy_event_fields"] = [
            {k: v for k, v in field.items() if k != "id"}
            for field in fields
            if not field["field_name"].startswith("event_data.")
        ]
    return result
