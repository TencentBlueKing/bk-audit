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

from django.utils import timezone

from apps.itsm.constants import TicketStatus
from apps.sops.constants import SOPSTaskStatus
from services.web.risk.constants import RiskStatus, TicketNodeStatus
from services.web.risk.itsm_timing import itsm_timing, load_itsm_times
from services.web.risk.models import TicketNode
from services.web.risk.utils.utils import parse_sops_time, resolve_task_times

EXTERNAL_UPDATE_FIELDS = (
    "status",
    "external_started_at",
    "external_finished_at",
    "local_finished_at",
    "sync_source",
    "terminal_reason",
)


def finish_node(node: TicketNode, *, source, reason, started_at=None, finished_at=None) -> bool:
    """在新建节点或持有节点行锁时调用，调用方同一次保存状态与首次完成信息。"""
    if node.local_finished_at or node.status == TicketNodeStatus.FINISHED:
        return False
    node.status = TicketNodeStatus.FINISHED
    node.external_started_at = started_at or node.external_started_at
    node.external_finished_at = finished_at
    node.local_finished_at = timezone.now()
    node.sync_source = source
    node.terminal_reason = reason
    return True


def update_itsm_timing(node: TicketNode, source: str) -> None:
    status = node.process_result.get("status") or {}
    if not node.external_started_at:
        node.external_started_at = parse_sops_time(status.get("submitted_at"))
    if status.get("current_status") in TicketStatus.get_finished_status():
        start, finish = load_itsm_times(node)
        finish_node(node, source=source, reason="terminal", started_at=start, finished_at=finish)


def update_sops_timing(node: TicketNode, source: str) -> None:
    status = node.process_result.get("status") or {}
    start, finish = resolve_task_times(status)
    if start:
        node.external_started_at = start
        node.sops_start_time = start.timestamp()
    elif node.sops_start_time is None:
        node.sops_start_time = node.timestamp
    if status.get("state") in SOPSTaskStatus.get_finished_status():
        if node.local_finished_at and not node.external_finished_at:
            node.external_finished_at = finish
        finish_node(node, source=source, reason="terminal", finished_at=finish)


def _interval(timing, metric, start, finish, *, reason=None, negative="clock_skew"):
    if not reason and (start is None or finish is None):
        reason = "missing"
    if not reason and finish < start:
        reason = negative
    timing[metric + "_seconds"] = None if reason else (finish - start).total_seconds()
    timing[metric + "_reason"] = reason


def sops_retry_snapshot(node, status):
    timing = _sops_timing(node, status)
    for key in ("external_started_at", "external_finished_at", "local_finished_at"):
        if timing[key]:
            timing[key] = timing[key].isoformat()
    return timing


def _sops_attempt_timing(node, attempt):
    # 旧版重试记录可能早于阶段流转记录，按最新一轮对齐。
    retries = sum(change.is_retry for change in node.status_transitions.all())
    if attempt > retries:
        return _sops_timing(node)
    history = (node.process_result or {}).get("retry_history") or []
    index = len(history) - retries + attempt - 1
    snapshot = history[index].get("timing") if index >= 0 else None
    if not snapshot:
        return {
            "external_id": str(((node.process_result or {}).get("task") or {}).get("task_id") or "") or None,
            "pa_id": node.pa_id,
            "result": history[index].get("state") if index >= 0 else None,
            "external_started_at": None,
            "external_finished_at": None,
            "local_finished_at": None,
            "sync_source": "unknown",
            "terminal_reason": "unknown",
        }
    timing = snapshot.copy()
    for key in ("external_started_at", "external_finished_at", "local_finished_at"):
        timing[key] = parse_sops_time(timing[key])
    return timing


def _sops_timing(node, status=None):
    process = node.process_result or {}
    if status is None:
        status = process.get("status") or {}
    result = status.get("state")
    task_id = str((process.get("task") or {}).get("task_id") or "") or None
    start, finish = resolve_task_times(status)
    source, reason = node.sync_source, node.terminal_reason
    if not reason and result in SOPSTaskStatus.get_finished_status():
        reason = "terminal" if task_id else "missing_id"
    if not reason and node.status == TicketNodeStatus.FINISHED:
        reason = "unknown" if task_id else "missing_id"
    return {
        "external_id": task_id,
        "pa_id": node.pa_id,
        "result": result,
        "external_started_at": node.external_started_at or start,
        "external_finished_at": node.external_finished_at or finish,
        "local_finished_at": node.local_finished_at,
        "sync_source": source or ("unknown" if reason else None),
        "terminal_reason": reason,
    }


def attach_external_timing(stages, ordered, as_of):
    by_id = {node.id: node for node in ordered}
    for stage in stages:
        stage["external"] = None
        if stage["stage"] not in (RiskStatus.AUTO_PROCESS, RiskStatus.FOR_APPROVE):
            continue
        node = by_id[stage["node_id"]]
        if stage["stage"] == RiskStatus.FOR_APPROVE:
            timing = itsm_timing(node)
        else:
            timing = _sops_attempt_timing(node, stage["attempt"])
        recorded_local = timing["local_finished_at"]
        for key in ("external_started_at", "external_finished_at", "local_finished_at"):
            if timing[key] and timing[key] > as_of:
                timing[key] = None
        start = timing["external_started_at"]
        finish = timing["external_finished_at"]
        local = timing["local_finished_at"]
        if recorded_local and not local:
            timing["sync_source"] = None
            if not finish:
                timing["terminal_reason"] = timing["result"] = None
        terminal_reason = timing["terminal_reason"]
        if terminal_reason != "terminal":
            timing["external_finished_at"] = finish = None
        missing_reason = terminal_reason if terminal_reason != "terminal" else None
        _interval(timing, "external_duration", start, finish, reason=missing_reason, negative="reversed")
        _interval(timing, "sync_delay", finish, local, reason=missing_reason)
        _interval(timing, "entry_to_start", stage["entered_at"], start, reason=stage["reason"])
        _interval(timing, "completion_to_exit", local, stage["exited_at"], reason=stage["reason"])
        stage["external"] = timing
