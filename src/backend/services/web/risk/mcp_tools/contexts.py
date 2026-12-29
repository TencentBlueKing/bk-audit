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
from typing import Any

from django.utils.translation import gettext
from pydantic import BaseModel, Field, StrictBool

from services.web.risk.constants import (
    RAW_EVENT_ID_REMARK,
    RISK_STRATEGY_FIELD_GROUPS,
    RISK_STRATEGY_SUMMARY_FIELDS,
    EventMappingFields,
)
from services.web.risk.mcp_tools.base import (
    RiskBatchRequest,
    RiskBatchResponse,
    load_strategies,
)
from services.web.risk.models import Risk
from services.web.scene.filters import annotate_drill_tools_visibility_by_scene
from services.web.strategy_v2.serializers import merge_select_field_type


class GetRiskStrategyContextsRequest(RiskBatchRequest):
    include_enum_mappings: StrictBool = Field(True, description="是否返回字段枚举映射")
    enum_mapping_limit: int = Field(50, strict=True, ge=0, description="每个字段最多返回的映射条数，0 表示全部")
    include_hidden_fields: StrictBool = Field(False, description="同时列出策略隐藏字段，下钻工具仍受风险归属场景限制")


class StrategyRef(BaseModel):
    strategy_id: int = Field(description="发现风险的策略 ID")
    scene_id: int | None = Field(description="风险快照中的归属场景，历史风险可为空")


class EnumMappings(BaseModel):
    collection_id: str | None = Field(description="枚举集合标识，未关联集合时为空")
    mappings: list[dict[str, Any]] = Field(description="当前字段的枚举原值与展示值映射")
    truncated: bool = Field(description="是否有映射因 enum_mapping_limit 限制未返回")


class DrillTool(BaseModel):
    uid: str = Field(description="绑定工具的唯一标识")
    version: int | None = Field(description="绑定的工具版本，未指定时为空")


class FieldDrill(BaseModel):
    drill_name: str | None = Field(description="页面字段上的下钻入口名称")
    tool_name: str | None = Field(description="绑定工具的显示名称")
    tool_type: str | None = Field(description="绑定工具的类型")
    tool: DrillTool = Field(description="绑定工具引用，仅用于定位页面查询入口")
    config: list[dict[str, Any]] = Field(description="该字段到下钻工具查询参数的绑定配置，实际查询需在页面执行")


class StrategyField(BaseModel):
    field_name: str = Field(description="字段标识，用于定位原始值")
    display_name: str = Field(description="页面展示的字段名")
    description: str = Field(description="字段的业务含义，未配置时为空字符串")
    field_type: str | None = Field(description="字段值的数据类型")
    is_show: bool = Field(description="策略是否默认展示该字段")
    drill_config: list[FieldDrill] = Field(description="风险归属场景可见的下钻工具及参数绑定")
    enum_mappings: EnumMappings | None = Field(None, description="枚举值说明，未请求或未配置时为空")


class StrategyContext(StrategyRef):
    strategy_available: bool = Field(description="是否有可展示的风险策略摘要")
    strategy_deleted: bool = Field(description="关联策略是否已标记删除，找不到策略时为 false")
    strategy_name: str | None = Field(description="可展示的当前策略名称")
    strategy_type: str | None = Field(description="策略类型")
    risk_level: str | None = Field(description="当前策略配置的风险等级，历史判定以风险详情为准")
    risk_hazard: str | None = Field(description="当前策略配置的风险危害")
    risk_guidance: str | None = Field(description="当前策略配置的处置建议")
    event_basic_field_configs: list[StrategyField] = Field(description="事件基本字段及其可见下钻配置")
    event_data_field_configs: list[StrategyField] = Field(description="事件扩展字段，用于解释 event_data")
    event_evidence_field_configs: list[StrategyField] = Field(description="事件证据字段，用于解释 event_evidence")
    risk_meta_field_config: list[StrategyField] = Field(description="风险基本信息字段及其工具绑定")


class GetRiskStrategyContextsResponse(RiskBatchResponse):
    risk_strategy_map: dict[str, StrategyRef] = Field(description="风险 ID 对应的策略和场景")
    strategies: list[StrategyContext] = Field(description="按策略与风险归属场景组合去重的策略口径")


def _project_field(field: dict, params: GetRiskStrategyContextsRequest) -> dict:
    result = {
        "field_name": field["field_name"],
        "display_name": field.get("display_name") or field["field_name"],
        "description": field.get("description") or "",
        "field_type": field.get("field_type"),
        "is_show": field.get("is_show", True),
        "drill_config": [
            {
                "drill_name": drill.get("drill_name"),
                "tool_name": drill["tool_name"],
                "tool_type": drill["tool_type"],
                "tool": {"uid": drill["tool"]["uid"], "version": drill["tool"].get("version")},
                "config": drill.get("config") or [],
            }
            for drill in field.get("drill_config") or []
            if drill.get("is_visible")
        ],
    }
    enum = field.get("enum_mappings")
    if params.include_enum_mappings and enum:
        mappings = enum.get("mappings") or []
        limit = params.enum_mapping_limit or len(mappings)
        result["enum_mappings"] = {
            "collection_id": enum.get("collection_id"),
            "mappings": mappings[:limit],
            "truncated": len(mappings) > limit,
        }
    return result


def _prepare_fields(strategy, group: str, include_hidden: bool) -> list[dict]:
    """在副本上补齐展示名和字段类型，避免修改同批其他场景复用的策略配置。"""
    fields = [
        dict(field)
        for field in getattr(strategy, group, None) or []
        if field.get("field_name") and (include_hidden or field.get("is_show", True))
    ]
    if group == "event_basic_field_configs":
        for field in fields:
            field["display_name"] = gettext(field.get("display_name") or field["field_name"])
            if field["field_name"] == EventMappingFields.RAW_EVENT_ID.field_name:
                field["description"] = str(RAW_EVENT_ID_REMARK)
    elif group == "event_data_field_configs":
        # 查询字段类型优先，旧策略没有 select 配置时保留字段自身的类型。
        typed = merge_select_field_type(strategy, [field.copy() for field in fields])
        for field, merged in zip(fields, typed, strict=True):
            field["field_type"] = merged.get("field_type") or field.get("field_type")
    return fields


def get_risk_strategy_contexts(params: GetRiskStrategyContextsRequest, risks: list[Risk]) -> dict:
    strategies = load_strategies(risks)
    refs = {}
    contexts = {}
    scene_fields = defaultdict(list)
    for risk in risks:
        # 同一策略的历史风险可能归属不同场景，工具可见性必须按各自的归属场景计算。
        key = (risk.strategy_id, risk.scene_id)
        refs[risk.risk_id] = {"strategy_id": risk.strategy_id, "scene_id": risk.scene_id}
        if key in contexts:
            continue
        strategy = strategies.get(risk.strategy_id)
        deleted = bool(strategy and strategy.is_deleted)
        if deleted:
            strategy = None
        context = {
            **refs[risk.risk_id],
            "strategy_available": strategy is not None,
            "strategy_deleted": deleted,
            **{name: getattr(strategy, name, None) for name in RISK_STRATEGY_SUMMARY_FIELDS},
            **{group: [] for group in RISK_STRATEGY_FIELD_GROUPS},
        }
        contexts[key] = context
        for group in RISK_STRATEGY_FIELD_GROUPS:
            fields = _prepare_fields(strategy, group, params.include_hidden_fields)
            scene_fields[risk.scene_id].extend((context[group], field) for field in fields)

    # 同场景合并查询，复用风险页的工具名称和可见性。MCP 仅投影场景可见的绑定。
    for scene_id, entries in scene_fields.items():
        annotated = annotate_drill_tools_visibility_by_scene([field for _, field in entries], scene_id)
        for (target, _), field in zip(entries, annotated, strict=True):
            target.append(_project_field(field, params))
    return {"risk_strategy_map": refs, "strategies": list(contexts.values())}
