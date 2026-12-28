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

from pydantic import BaseModel, Field

from services.web.risk.constants import (
    RiskDisplayStatus,
    RiskLabel,
    resolve_bksec_ticket_status,
)
from services.web.strategy_v2.constants import RiskLevel


# 列表按需返回标签，详情固定返回标签。两者的单个标签结构相同。
class RiskTag(BaseModel):
    tag_id: int = Field(description="策略标签 ID")
    tag_name: str = Field(description="策略标签名称")


def risk_facts(risk, strategy, scene_name) -> dict:
    """列表与详情共用风险快照，策略或场景缺失时保留原始归属 ID。"""
    ticket = resolve_bksec_ticket_status(risk.bksec_push_status, risk.bksec_ticket_finished)
    # 历史快照存在小写等级。与产品的大小写不敏感筛选对齐，不能用当前策略补写历史等级。
    level = (risk.risk_level or "").upper()
    if level not in RiskLevel.values:
        level = None
    return {
        "risk_id": risk.risk_id,
        "title": risk.title,
        "risk_level": level,
        "risk_level_label": str(RiskLevel.get_label(level)) if level else None,
        "status": risk.display_status,
        "status_label": str(RiskDisplayStatus.get_label(risk.display_status)),
        "risk_label": risk.risk_label,
        "risk_label_name": str(RiskLabel.get_label(risk.risk_label)) if risk.risk_label else None,
        "bksec_ticket_status": ticket.value,
        "bksec_ticket_status_label": str(ticket.label),
        "strategy_id": risk.strategy_id,
        "strategy_name": strategy.strategy_name if strategy and not strategy.is_deleted else None,
        "scene_id": risk.scene_id,
        "scene_name": scene_name,
        "event_time": risk.event_time.isoformat(),
        "event_end_time": risk.event_end_time.isoformat() if risk.event_end_time else None,
        "last_operate_time": risk.last_operate_time.isoformat() if risk.last_operate_time else None,
        "operator": risk.operator or [],
        "current_operator": risk.current_operator or [],
        "notice_users": risk.notice_users or [],
        "has_report": risk.has_report,
    }
