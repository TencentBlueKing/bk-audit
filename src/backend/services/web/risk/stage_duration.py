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

from services.web.risk.constants import ItsmVersion, RiskStage, RiskStatus
from services.web.risk.external_timing import attach_external_timing
from services.web.risk.handlers.ticket import (
    AutoProcess,
    CloseRisk,
    ForApprove,
    NewRisk,
    ReOpen,
)
from services.web.risk.models import Risk, TicketNode

STAGE_BY_ACTION = {
    NewRisk.__name__: RiskStatus.NEW,
    ForApprove.__name__: RiskStatus.FOR_APPROVE,
    AutoProcess.__name__: RiskStatus.AUTO_PROCESS,
    ReOpen.__name__: RiskStatus.AWAIT_PROCESS,
}


def _order_key(node: TicketNode) -> tuple[float, int]:
    # 同一轮内，建单先于其他操作，关单是终点。其余节点的先后不能从 ID 推断。
    priority = {NewRisk.__name__: 0, CloseRisk.__name__: 3, ReOpen.__name__: 4}
    return node.timestamp, priority.get(node.action, 1)


def _attempt_key(node: TicketNode) -> tuple[str, str] | None:
    """同一个工单或任务的刷新节点只用于展示。缺少标识时保留独立节点。"""
    result = node.process_result or {}
    if node.action == ForApprove.__name__:
        ticket = result.get("ticket") or {}
        identifier = ticket.get("sn" if node.itsm_version == ItsmVersion.V3 else "id")
        return (node.itsm_version, str(identifier)) if identifier else None
    if node.action == AutoProcess.__name__:
        identifier = (result.get("task") or {}).get("task_id")
        return (node.action, str(identifier)) if identifier else None
    return None


def _interval(start: datetime | None, end: datetime | None, negative_reason: str) -> tuple[float | None, str | None]:
    if start is None or end is None:
        return None, "missing_creation"
    if end < start:
        return None, negative_reason
    return (end - start).total_seconds(), None


def _round(number, start, closed_at, gap, gap_reason):
    total, reason = _interval(start, closed_at, "reversed") if closed_at else (None, None)
    return {
        "round": number,
        "started_at": start,
        "closed_at": closed_at,
        "total_seconds": total,
        "total_reason": reason,
        "close_gap_seconds": gap,
        "close_gap_reason": gap_reason,
    }


def build_timeline(risk: Risk, nodes: Iterable[TicketNode], as_of: datetime) -> dict:
    """按实际流转切分阶段，节点的运行状态可能在离开阶段后才更新。"""
    events = []
    stages = []
    attempts = Counter()
    created_at = closed_at = None
    rounds = []
    round_number = 1
    round_start = None
    active = None
    close_gap = close_gap_reason = None
    cutoff = as_of.timestamp()
    ordered = sorted((n for n in nodes if n.timestamp <= cutoff), key=lambda n: (*_order_key(n), n.id))
    ties = Counter(_order_key(n) for n in ordered)
    stage_ties = Counter()
    seen_attempts = set()
    transitions = []
    boundaries = []
    for node in ordered:
        at = datetime.fromtimestamp(node.timestamp, timezone.utc)
        ambiguous = ties[_order_key(node)] > 1
        if node.action == ReOpen.__name__:
            round_number += 1
        events.append(
            {"node_id": node.id, "action": node.action, "timestamp": at, "ambiguous": ambiguous, "round": round_number}
        )
        stage = STAGE_BY_ACTION.get(node.action)
        key = _attempt_key(node)
        if (stage or node.action == CloseRisk.__name__) and key not in seen_attempts:
            boundaries.append((node.timestamp, _order_key(node)[1], node, stage))
            stage_ties[_order_key(node)] += 1
            if key:
                seen_attempts.add(key)
        for change in node.status_transitions.all():
            if change.timestamp > cutoff:
                continue
            transition = {
                "node_id": node.id,
                "timestamp": datetime.fromtimestamp(change.timestamp, timezone.utc),
                "from_status": change.from_status,
                "to_status": change.to_status,
            }
            if change.external_status:
                transition["external_status"] = change.external_status
            transitions.append(transition)
            if change.is_retry:
                boundaries.append((change.timestamp, 2, node, RiskStatus.AUTO_PROCESS))
            elif change.to_status == RiskStatus.AWAIT_PROCESS and node.action != ReOpen.__name__:
                boundaries.append((change.timestamp, 2, node, RiskStatus.AWAIT_PROCESS))
            elif change.to_status == RiskStatus.AUTO_PROCESS and node.action != AutoProcess.__name__:
                boundaries.append((change.timestamp, 2, node, RiskStage.DISPATCH_PENDING))

    round_number = 1
    for timestamp, _, node, stage in sorted(boundaries, key=lambda item: item[:2]):
        at = datetime.fromtimestamp(timestamp, timezone.utc)
        if node.action == ReOpen.__name__:
            round_number += 1
            round_start = at
            closed_at = close_gap = close_gap_reason = None
        elif closed_at and stage is not None and stage != RiskStatus.NEW:
            # 关单后的外部状态回写不能让风险单重新进入在途阶段。
            continue
        if active and active["stage"] == RiskStatus.FOR_APPROVE and stage == RiskStatus.AUTO_PROCESS:
            # 旧审批只有发起记录，不能用执行时间倒推审批结束时间。
            active["reason"] = active["reason"] or "missing_transition"
            stages.append(
                {
                    **active,
                    "stage": RiskStage.DISPATCH_PENDING,
                    "entered_at": None,
                    "exited_at": at,
                }
            )
            active = None
        if active:
            active["exited_at"] = at
            if not active["reason"]:
                active["duration_seconds"] = (at - active["entered_at"]).total_seconds()
        if stage is None:
            closed_at = at
            close_gap_reason = active["reason"] if active else "missing_stage"
            close_gap = None if close_gap_reason else 0
            active = None
            rounds.append(_round(round_number, round_start, closed_at, close_gap, close_gap_reason))
            continue
        if stage == RiskStatus.NEW and created_at is None:
            created_at = round_start = at
        attempts[node.id, stage] += 1
        active = {
            "node_id": node.id,
            "attempt": attempts[node.id, stage],
            "round": round_number,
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

    attach_external_timing(stages, ordered, as_of)
    delay, delay_reason = _interval(risk.event_time, created_at, "clock_skew")
    if not closed_at and ordered:
        rounds.append(_round(round_number, round_start, None, None, None))
    total = total_reason = None
    if closed_at:
        total_reason = next((item["total_reason"] for item in rounds if item["total_reason"]), None)
        if total_reason == "missing_creation" and created_at and created_at > rounds[0]["closed_at"]:
            total_reason = "reversed"
        if not total_reason:
            total = sum(item["total_seconds"] for item in rounds)
    return {
        "risk_id": risk.risk_id,
        "strategy_id": risk.strategy_id,
        "as_of": as_of,
        "created_at": created_at,
        "creation_delay_seconds": delay,
        "creation_delay_reason": delay_reason,
        "rounds": rounds,
        "events": events,
        "transitions": sorted(transitions, key=lambda item: item["timestamp"]),
        "stages": stages,
        "closed_at": closed_at,
        "close_gap_seconds": close_gap,
        "close_gap_reason": close_gap_reason,
        "total_seconds": total,
        "total_reason": total_reason,
    }
