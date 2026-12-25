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

from collections import Counter
from datetime import datetime, timezone
from typing import Iterable

from services.web.risk.constants import RiskStatus
from services.web.risk.handlers.ticket import (
    AutoProcess,
    CloseRisk,
    ForApprove,
    NewRisk,
)
from services.web.risk.models import Risk, TicketNode

STAGE_BY_ACTION = {
    NewRisk.__name__: RiskStatus.NEW,
    ForApprove.__name__: RiskStatus.FOR_APPROVE,
    AutoProcess.__name__: RiskStatus.AUTO_PROCESS,
}


def _order_key(node: TicketNode) -> tuple[float, int]:
    # 同一轮内，建单先于其他操作，关单是终点。其余节点的先后不能从 ID 推断。
    priority = {NewRisk.__name__: 0, CloseRisk.__name__: 2}
    return node.timestamp, priority.get(node.action, 1)


def _interval(start: datetime | None, end: datetime | None, negative_reason: str) -> tuple[float | None, str | None]:
    if start is None or end is None:
        return None, "missing_creation"
    if end < start:
        return None, negative_reason
    return (end - start).total_seconds(), None


def build_timeline(risk: Risk, nodes: Iterable[TicketNode], as_of: datetime) -> dict:
    """按实际流转切分阶段，节点的运行状态可能在离开阶段后才更新。"""
    events = []
    stages = []
    created_at = closed_at = None
    active = None
    close_gap = close_gap_reason = None
    cutoff = as_of.timestamp()
    ordered = sorted((n for n in nodes if n.timestamp <= cutoff), key=lambda n: (*_order_key(n), n.id))
    ties = Counter(_order_key(n) for n in ordered)
    stage_ties = Counter(_order_key(n) for n in ordered if n.action in STAGE_BY_ACTION)
    for node in ordered:
        at = datetime.fromtimestamp(node.timestamp, timezone.utc)
        ambiguous = ties[_order_key(node)] > 1
        events.append({"node_id": node.id, "action": node.action, "timestamp": at, "ambiguous": ambiguous})
        stage = STAGE_BY_ACTION.get(node.action)
        if not stage and node.action != CloseRisk.__name__:
            continue
        if active:
            active["exited_at"] = at
            if not active["reason"]:
                active["duration_seconds"] = (at - active["entered_at"]).total_seconds()
        if node.action == CloseRisk.__name__:
            closed_at = at
            close_gap_reason = active["reason"] if active else "missing_stage"
            close_gap = None if close_gap_reason else 0
            active = None
            continue
        if stage == RiskStatus.NEW and created_at is None:
            created_at = at
        active = {
            "node_id": node.id,
            "stage": stage,
            "entered_at": at,
            "exited_at": None,
            "duration_seconds": None,
            "elapsed_seconds": None,
            "reason": "ambiguous" if stage_ties[_order_key(node)] > 1 else None,
        }
        stages.append(active)

    if active and not active["reason"]:
        active["elapsed_seconds"] = (as_of - active["entered_at"]).total_seconds()

    delay, delay_reason = _interval(risk.event_time, created_at, "clock_skew")
    total, total_reason = _interval(created_at, closed_at, "reversed") if closed_at else (None, None)
    return {
        "risk_id": risk.risk_id,
        "strategy_id": risk.strategy_id,
        "as_of": as_of,
        "created_at": created_at,
        "creation_delay_seconds": delay,
        "creation_delay_reason": delay_reason,
        "events": events,
        "stages": stages,
        "closed_at": closed_at,
        "close_gap_seconds": close_gap,
        "close_gap_reason": close_gap_reason,
        "total_seconds": total,
        "total_reason": total_reason,
    }
