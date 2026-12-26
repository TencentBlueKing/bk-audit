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

import re
from types import SimpleNamespace
from typing import Annotated, Any, Literal

from django.db.models import Q
from django.db.models.functions import Substr
from pydantic import (
    BaseModel,
    Field,
    StrictBool,
    StrictFloat,
    StrictInt,
    StringConstraints,
    model_validator,
)
from rest_framework.exceptions import NotFound

from core.mcp.base import MCPRequest, check_limit
from services.web.risk.constants import (
    BkSecTicketStatus,
    EventBasicField,
    EventFilterOperator,
    RiskDisplayStatus,
    RiskLabel,
    bksec_ticket_status_filter,
)
from services.web.risk.mcp_tools.base import project_event_data
from services.web.risk.mcp_tools.overview import (
    GetRiskOverviewRequest,
    GetRiskOverviewResponse,
    get_risk_overview,
)
from services.web.risk.mcp_tools.search_common import risk_facts
from services.web.risk.mcp_tools.search_filters import PositiveID, RiskScope, load_view
from services.web.risk.models import Risk
from services.web.risk.serializers import EventFieldFilterItemSerializer
from services.web.scene.models import Scene
from services.web.strategy_v2.constants import RiskLevel

__all__ = [
    "GetRiskOverviewRequest",
    "GetRiskOverviewResponse",
    "ListRisksRequest",
    "ListRisksResponse",
    "get_risk_overview",
    "list_risks",
]

NonBlank = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
# 事件值是查询字面量，裁剪首尾空格会改变等值、包含和集合谓词。
Scalar = Annotated[str, StringConstraints(min_length=1)] | StrictInt | StrictFloat | StrictBool


class EventFilter(MCPRequest):
    field: NonBlank = Field(description="使用概览返回的 field_name，例如 client_ip")
    display_name: NonBlank = Field(description="与事件字段配置一致的显示名")
    operator: EventFilterOperator
    value: Scalar | list[Scalar] = Field(
        description="IN、NOT IN 传非空数组，其余操作符传单值。文本保留首尾空格，event_time 按 YYYY-MM-DD HH:mm:ss 传入。"
    )
    type: Literal["basic_event_field"] | None = Field(default=None, description="仅基本事件字段传 basic_event_field")

    @model_validator(mode="after")
    def validate_condition(self):
        if self.type and self.field not in EventBasicField.values:
            raise ValueError("基本事件字段不在可用范围内")
        if self.field in EventBasicField.values:
            self.type = "basic_event_field"
        if self.operator in (EventFilterOperator.IN, EventFilterOperator.NOT_IN):
            if not isinstance(self.value, list) or not self.value:
                raise ValueError("IN、NOT IN 需要非空数组")
        elif isinstance(self.value, list):
            raise ValueError("多值条件请使用 IN 或 NOT IN")
        values = self.value if isinstance(self.value, list) else [self.value]
        if any(isinstance(value, str) and not value.strip() for value in values):
            raise ValueError("事件筛选值不能为空白")
        condition = self.model_dump(mode="json", exclude_none=True)
        if self.field == EventBasicField.EVENT_TIME:
            # BKBase 按 dtEventTime 文本比较，避免将时区偏移或毫秒直接拼入谓词。
            if any(
                not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}", value)
                for value in values
            ):
                raise ValueError("event_time 需要 YYYY-MM-DD HH:mm:ss 格式")
            serializer = EventFieldFilterItemSerializer(
                data=[dict(condition, value=value) for value in values], many=True
            )
        else:
            serializer = EventFieldFilterItemSerializer(data=condition)
        if not serializer.is_valid():
            raise ValueError(str(serializer.errors))
        return self


class RiskTag(BaseModel):
    tag_id: int
    tag_name: str


class RiskListItem(BaseModel):
    """仅 risk_id 固定返回。其余属性按 returned_fields 投影。"""

    risk_id: str
    title: str | None = None
    risk_level: RiskLevel | None = None
    risk_level_label: str | None = None
    status: RiskDisplayStatus | None = None
    status_label: str | None = None
    risk_label: RiskLabel | None = None
    risk_label_name: str | None = None
    bksec_ticket_status: BkSecTicketStatus | None = None
    bksec_ticket_status_label: str | None = None
    strategy_id: int | None = None
    strategy_name: str | None = None
    scene_id: int | None = None
    scene_name: str | None = None
    tags: list[RiskTag] | None = None
    event_time: str | None = None
    event_end_time: str | None = None
    last_operate_time: str | None = None
    operator: list[str] | None = None
    current_operator: list[str] | None = None
    notice_users: list[str] | None = None
    has_report: bool | None = None
    experience_count: int | None = None
    event_content: str | None = None
    event_content_truncated: bool | None = None
    event_data: dict[str, Any] | None = None


class ListRisksRequest(RiskScope):
    """同字段多值取并集，跨字段取交集。"""

    tag_ids: list[PositiveID] = Field(default_factory=list, description="策略标签 ID")
    risk_ids: list[NonBlank] = Field(default_factory=list, description="风险 ID")
    statuses: list[RiskDisplayStatus] = Field(default_factory=list, description="风险展示状态")
    risk_levels: list[RiskLevel] = Field(default_factory=list, description="风险等级")
    risk_labels: list[RiskLabel] = Field(default_factory=list, description="风险标记")
    bksec_ticket_statuses: list[BkSecTicketStatus] = Field(default_factory=list, description="BKSEC 工单状态")
    has_report: StrictBool | None = Field(default=None, description="是否已生成报告")
    operators: list[NonBlank] = Field(default_factory=list, description="责任人")
    current_operators: list[NonBlank] = Field(default_factory=list, description="当前处理人")
    notice_users: list[NonBlank] = Field(default_factory=list, description="关注人")
    title: NonBlank | None = Field(default=None, description="标题包含的文本")
    event_content: NonBlank | None = Field(default=None, description="事件详情包含的文本")
    event_type: NonBlank | None = Field(default=None, description="风险包含的事件类型")
    event_filters: list[EventFilter] = Field(
        default_factory=list,
        description='关联事件条件取交集，同字段多值可用 IN。例如 [{"field":"port","display_name":"端口","operator":"IN","value":[80,443]}]。'
        '只统计实际匹配事件的风险。未指定起点时按产品默认检索近 180 天事件分区。',
    )
    sort: list[NonBlank] = Field(
        default=["-event_time"],
        min_length=1,
        description="按顺序指定 risk_level、event_time、last_operate_time、risk_id、display_status，负号表示降序。"
        "例 [-risk_level,-event_time]。事件排序如 -event_data.port，仅限一个已筛选字段。",
    )
    page: int = Field(default=1, strict=True, ge=1, description="页码，从 1 开始")
    page_size: int = Field(default=20, strict=True, ge=1, description="每页风险数")
    event_content_max_length: int = Field(default=300, strict=True, ge=0, description="事件正文字符上限，0 不截断")
    include_event_data: StrictBool = Field(default=False, description="返回策略展示字段，默认仅返回事件筛选命中的字段")
    fields: list[NonBlank] | None = Field(
        default=None,
        description="字段投影，如 [title,status]，始终保留 risk_id。可选：" + "、".join(RiskListItem.model_fields),
    )

    @model_validator(mode="after")
    def validate_query(self):
        check_limit(self.page_size, "MCP_RISK_MAX_PAGE_SIZE")
        if set(self.fields or []) - RiskListItem.model_fields.keys():
            raise ValueError("fields 含不可返回字段")
        allowed = {"risk_level", "event_time", "last_operate_time", "risk_id", "display_status"}
        event_fields = {f"event_data.{item.field}" for item in self.event_filters if not item.type}
        for item in self.sort:
            key = item.removeprefix("-")
            if key not in allowed and not (key in event_fields and len(self.sort) == 1):
                raise ValueError("排序字段不可用，关联事件排序需要单独指定已筛选的扩展字段")
        return self

    def filters(self):
        filters = super().filters()
        filters.update(
            {
                "risk_id": self.risk_ids,
                "tag_objs__in": self.tag_ids,
                "display_status": self.statuses,
                "risk_level": self.risk_levels,
                "risk_label": self.risk_labels,
                "has_report": self.has_report,
                "operator__contains": self.operators,
                "current_operator__contains": self.current_operators,
                "notice_users__contains": self.notice_users,
            }
        )
        for field in ("title", "event_content", "event_type"):
            if value := getattr(self, field):
                filters[f"{field}__contains"] = [value]
        return filters

    def order_fields(self):
        # 事件字段只支持单字段排序，交给 BKBase 按事件时间处理同值项。
        if self.sort[0].lstrip("-").startswith("event_data."):
            return self.sort
        # 批量生成的风险可能具有相同的首次发现时间，分页需要唯一的末级排序键。
        if any(field.lstrip("-") == "risk_id" for field in self.sort):
            return self.sort
        return [*self.sort, "-risk_id"]

    def returned_fields(self):
        if self.fields is not None:
            selected = list(dict.fromkeys(["risk_id", *self.fields]))
            if "event_content" in selected and "event_content_truncated" not in selected:
                selected.append("event_content_truncated")
            return selected
        return [
            key
            for key in RiskListItem.model_fields
            if key != "event_data" or self.include_event_data or self.event_filters
        ]


class ListRisksResponse(BaseModel):
    total: int
    page: int
    page_size: int
    returned_fields: list[str]
    items: list[RiskListItem]


def _retrieve(params, resource, queryset):
    request = SimpleNamespace(query_params={"page": str(params.page), "page_size": str(params.page_size)})
    kwargs = {
        "request": request,
        "order_fields": params.order_fields(),
        "pagination_class": resource._build_export_pagination_class(params.page_size),
    }
    if params.event_filters:
        filters = [item.model_dump(mode="json", exclude_none=True) for item in params.event_filters]
        resource._duplicate_event_field_map = {}
        queryset = resource._filter_queryset_by_event_data_fields(queryset, filters)
        # 空权限域、无匹配策略时不进入外部查询，也不将空条件传给上游。
        if not queryset.exists():
            return [], 0
        rows, page, _ = resource.retrieve_via_bkbase(
            base_queryset=queryset,
            event_filters=filters,
            # MCP 只统计实际命中事件的风险，不沿用 Web 手工录入中的置顶占位。
            prepend_unsynced=False,
            thedate_range=resource._extract_thedate_range(params.filters()),
            **kwargs,
        )
        # BKBase 资产同步可能滞后，按当前权限一次性复核本页，异常时不返回旧授权数据或计数。
        ids = {row.pk for row in rows}
        if ids and set(queryset.filter(pk__in=ids).values_list("pk", flat=True)) != ids:
            raise RuntimeError("关联事件与当前风险可见范围不一致")
    else:
        rows, page, _ = resource.retrieve_via_db(base_queryset=queryset, **kwargs)
    return rows, page.page.paginator.count


def _render_rows(params, resource, rows, fields):
    risk_ids = [row.risk_id for row in rows]
    experiences = resource._fetch_experiences(risk_ids) if "experience_count" in fields else {}
    scene_names = {}
    if "scene_name" in fields:
        scene_names = dict(Scene.objects.filter(pk__in={row.scene_id for row in rows}).values_list("pk", "name"))
    limit = params.event_content_max_length
    contents = {}
    if "event_content" in fields or "event_content_truncated" in fields:
        # Web 查询对正文有固定裁剪且 defer 原文。每页一次批量读取，多取一个字符用于判断截断。
        content = Substr("event_content", 1, limit + 1) if limit else "event_content"
        contents = dict(Risk.objects.filter(pk__in=risk_ids).values_list("pk", content))
    items = []
    for row in rows:
        item = risk_facts(row, row.strategy, scene_names.get(row.scene_id))
        item["experience_count"] = experiences.get(row.risk_id, 0)
        if "tags" in fields:
            item["tags"] = [
                {"tag_id": rel.tag_id, "tag_name": rel.tag.tag_name} for rel in row.strategy.prefetched_tags
            ]
        text = contents.get(row.risk_id)
        item["event_content_truncated"] = bool(limit and text and len(text) > limit)
        item["event_content"] = text[:limit] if item["event_content_truncated"] else text
        if "event_data" in fields:
            data, _ = project_event_data(
                getattr(row, "filtered_event_data", row.event_data), row.strategy, "strategy_display", 0
            )
            if params.event_filters and not params.include_event_data:
                data = {f.field: data[f.field] for f in params.event_filters if not f.type and f.field in data}
            item["event_data"] = data
        items.append({key: item[key] for key in fields})
    return items


def list_risks(params: ListRisksRequest, username: str, namespace: str) -> dict:
    resource, queryset = load_view(params, username, params.view_type)
    if params.bksec_ticket_statuses:
        condition = Q()
        for status in params.bksec_ticket_statuses:
            condition |= bksec_ticket_status_filter(status)
        queryset = queryset.filter(condition)
    try:
        rows, total = _retrieve(params, resource, queryset)
    except NotFound as exc:
        raise ValueError("页码超出可查询范围") from exc
    fields = params.returned_fields()
    return {
        "page": params.page,
        "page_size": params.page_size,
        "total": total,
        "returned_fields": fields,
        "items": _render_rows(params, resource, rows, fields),
    }
