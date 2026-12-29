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

from dateutil.relativedelta import relativedelta
from django.utils import timezone
from pydantic import BaseModel, Field, StrictBool

from services.web.risk.constants import (
    BKSEC_TICKET_STATUS_DESCRIPTIONS,
    RISK_DISPLAY_STATUS_DESCRIPTIONS,
    RISK_LABEL_DESCRIPTIONS,
    RISK_VIEW_TYPE_DESCRIPTIONS,
    BkSecTicketStatus,
    RiskDisplayStatus,
    RiskLabel,
    RiskViewType,
)
from services.web.risk.mcp_tools.search_filters import PositiveID, RiskScope, load_view
from services.web.risk.resources.risk import ListEventFieldsByStrategy
from services.web.strategy_v2.constants import RiskLevel


class GetRiskOverviewRequest(RiskScope):
    include_view_counts: StrictBool = Field(default=True, description="同时统计全部风险和四个个人视图")
    top_n: int = Field(default=20, strict=True, ge=0, description="已废弃，仅兼容旧请求，概览不再返回分组排行")
    include_event_fields_for_strategy_ids: list[PositiveID] = Field(
        default_factory=list, description="查询当前范围内指定策略可用的事件检索字段"
    )
    include_schema_definitions: StrictBool = Field(default=True, description="返回视图和状态口径")


class RiskSummary(BaseModel):
    total_risks: int = Field(description="当前视图内符合筛选条件的去重风险数")
    view_counts: dict[str, int] | None = Field(None, description="相同筛选条件下各视图的风险数，视图可重叠，不可直接相加")
    view_counts_note: str | None = Field(None, description="视图计数的授权和重叠口径")


class StrategyEventField(BaseModel):
    field_name: str = Field(description="字段标识，用于定位原始值")
    display_name: str = Field(description="页面展示的字段名")
    field_type: str | None = Field(description="字段值的数据类型")
    type: str | None = Field(None, description="基本字段为 basic_event_field，同名扩展字段为 event_data_field，筛选时原样传入")


class GetRiskOverviewResponse(BaseModel):
    applied_filters: RiskScope = Field(description="本次统计应用的视图、时间和归属范围")
    summary: RiskSummary = Field(description="当前筛选范围的风险计数")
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
    # load_view 已按权限过滤并去重，只投影主键，避免物化风险正文和 JSON。
    data = {"total_risks": queryset.values("risk_id").count()}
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


def get_risk_overview(params: GetRiskOverviewRequest, username: str) -> dict:
    # 所有视图和字段发现共用同一窗口，只传一端时不补另一端。
    if params.start_time is None and params.end_time is None:
        end = timezone.localtime()
        params = params.model_copy(update={"start_time": end - relativedelta(months=6), "end_time": end})
    _, queryset = load_view(params, username, params.view_type)
    result = {
        "applied_filters": params.model_dump(mode="json", include=set(RiskScope.model_fields)),
        "summary": _summary(queryset, params, username),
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
