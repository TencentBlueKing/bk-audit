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


def _round(number, start, closed_at):
    total, reason = _interval(start, closed_at, "reversed") if closed_at else (None, None)
    return {
        "round": number,
        "started_at": start,
        "closed_at": closed_at,
        "total_seconds": total,
        "total_reason": reason,
    }


def _collect_boundaries(ordered, cutoff):
    """只有实际流转及当前任务重试才参与阶段切分。"""
    stage_ties = Counter()
    seen_attempts = set()
    boundaries = []
    for node in ordered:
        stage = STAGE_BY_ACTION.get(node.action)
        key = _attempt_key(node)
        if (stage or node.action == CloseRisk.__name__) and key not in seen_attempts:
            boundaries.append((node.timestamp, _order_key(node)[1], node, stage, False))
            stage_ties[_order_key(node)] += 1
            if key:
                seen_attempts.add(key)
        for change in node.status_transitions.all():
            if change.timestamp > cutoff:
                continue
            if change.is_retry:
                # 旧任务重试仅更新执行记录，当前风险阶段由实际流转决定。
                if change.to_status == RiskStatus.AUTO_PROCESS:
                    boundaries.append((change.timestamp, 2, node, RiskStatus.AUTO_PROCESS, True))
            elif change.to_status == RiskStatus.AWAIT_PROCESS and node.action != ReOpen.__name__:
                boundaries.append((change.timestamp, 2, node, RiskStatus.AWAIT_PROCESS, False))
            elif change.to_status == RiskStatus.AUTO_PROCESS and node.action != AutoProcess.__name__:
                boundaries.append((change.timestamp, 2, node, RiskStage.DISPATCH_PENDING, False))

    return boundaries, stage_ties


def build_timeline(risk: Risk, nodes: Iterable[TicketNode], as_of: datetime) -> dict:
    """按实际流转切分阶段，节点的运行状态可能在离开阶段后才更新。"""
    stages = []
    attempts = Counter()
    created_at = closed_at = None
    rounds = []
    round_start = None
    active = None
    cutoff = as_of.timestamp()
    ordered = sorted((n for n in nodes if n.timestamp <= cutoff), key=lambda n: (*_order_key(n), n.id))
    boundaries, stage_ties = _collect_boundaries(ordered, cutoff)
    dispatch_times = {timestamp for timestamp, _, _, stage, _ in boundaries if stage == RiskStage.DISPATCH_PENDING}

    def boundary_order(item):
        timestamp, priority, _, stage, _ = item
        # 同时发生的审批通过先进入待派发，再由实际执行节点离开。
        if stage == RiskStatus.AUTO_PROCESS and timestamp in dispatch_times:
            priority = 2.5
        return timestamp, priority

    round_number = 1
    for timestamp, _, node, stage, is_retry in sorted(boundaries, key=boundary_order):
        at = datetime.fromtimestamp(timestamp, timezone.utc)
        if node.action == ReOpen.__name__:
            round_number += 1
            round_start = at
            closed_at = None
        elif closed_at and stage != RiskStatus.NEW:
            # 每轮只取首次关单，保留其后的操作记录直到重开。
            continue
        if is_retry and active and active["node_id"] != node.id:
            # 同为自动处理中时，重试旧任务也不能截断另一个任务。
            if active["stage"] in (RiskStatus.AUTO_PROCESS, RiskStatus.FOR_APPROVE):
                continue
        if active and active["stage"] == RiskStatus.FOR_APPROVE and stage == RiskStatus.AUTO_PROCESS:
            # 旧审批只有发起记录，不能用执行时间倒推审批结束时间。
            active["reason"] = active["reason"] or "missing_transition"
            active["in_progress"] = False
            # 首次确认已离开的时间只用于归属缺失样本，不能作为审批退出时间。
            active["exit_observed_at"] = at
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
            active["in_progress"] = False
            active["exited_at"] = at
            if not active["reason"]:
                active["duration_seconds"] = (at - active["entered_at"]).total_seconds()
        if stage is None:
            closed_at = at
            active = None
            rounds.append(_round(round_number, round_start, closed_at))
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
            "in_progress": True,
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
        rounds.append(_round(round_number, round_start, None))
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
        "stages": stages,
        "closed_at": closed_at,
        "total_seconds": total,
        "total_reason": total_reason,
    }
