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

from datetime import datetime
from typing import Annotated

from pydantic import Field, model_validator
from rest_framework import serializers

from apps.permission.handlers.actions.action import ActionEnum
from core.mcp.base import MCPRequest
from services.web.common.constants import ScopeType
from services.web.common.scope_permission import ScopeContext, ScopePermission
from services.web.risk.constants import RiskDisplayStatus, RiskViewType
from services.web.risk.resources.risk import ListRiskMetaBase

PositiveID = Annotated[int, Field(strict=True, gt=0)]


class RiskScope(MCPRequest):
    """概览与列表共用事件时间和权限域，时间区间左闭右开。"""

    view_type: RiskViewType = Field(default=RiskViewType.ALL, description="风险列表视图")
    scene_ids: list[PositiveID] = Field(default_factory=list, description="风险归属场景 ID，多个取并集")
    strategy_ids: list[PositiveID] = Field(default_factory=list, description="命中策略 ID，多个取并集")
    start_time: datetime | None = Field(default=None, description="首次发现时间起点（含），ISO 8601")
    end_time: datetime | None = Field(default=None, description="首次发现时间终点（不含），ISO 8601")

    @model_validator(mode="after")
    def validate_time(self):
        # 沿用 Web 的时区处理，避免混用带偏移和本地时间时切错日期分区。
        field = serializers.DateTimeField()
        if self.start_time:
            self.start_time = field.enforce_timezone(self.start_time)
        if self.end_time:
            self.end_time = field.enforce_timezone(self.end_time)
        if self.start_time and self.end_time and self.start_time >= self.end_time:
            raise ValueError("start_time 必须早于 end_time")
        return self

    def filters(self) -> dict:
        filters = {}
        if self.start_time:
            filters["event_time__gte"] = [self.start_time]
        if self.end_time:
            filters["event_time__lt"] = [self.end_time]
        if self.strategy_ids:
            filters["strategy_id"] = self.strategy_ids
        return filters


def load_view(params: RiskScope, username: str, view_type: RiskViewType):
    """六个视图分别走产品权限查询，个人视图不叠加全部风险的 IAM 条件。"""
    resource = ListRiskMetaBase.risk_cls_map[view_type]()
    queryset = resource.load_risks(params.filters(), username=username)
    if view_type == RiskViewType.SCENE:
        scene_ids = ScopePermission(username).get_scene_ids(ScopeContext(ScopeType.CROSS_SCENE), ActionEnum.VIEW_SCENE)
        queryset = queryset.filter(scene_id__in=scene_ids).exclude(display_status=RiskDisplayStatus.PENDING_CONFIRM)
    return resource, resource.filter_by_scene_ids(queryset, params.scene_ids).order_by().distinct()
