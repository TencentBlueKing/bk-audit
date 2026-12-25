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
from services.web.risk.constants import RiskStatus, SyncSource, TicketNodeStatus
from services.web.risk.itsm_timing import itsm_timing, load_itsm_times
from services.web.risk.models import TicketNode
from services.web.risk.utils.utils import (
    iter_status_nodes,
    parse_sops_time,
    resolve_task_times,
)

EXTERNAL_UPDATE_FIELDS = (
    "status",
    "external_started_at",
    "external_finished_at",
    "local_finished_at",
    "sync_source",
    "terminal_reason",
)


SOPS_UPDATE_FIELDS = ("process_result", "duration", "sops_start_time", *EXTERNAL_UPDATE_FIELDS)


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


def _attempt_times(node, status):
    start, finish = resolve_task_times(status)
    history = (node.process_result or {}).get("retry_history") or []
    if history:
        # 同一任务重试会沿用原任务起止字段，不能把上一轮的时间当作本轮的边界。
        previous = history[-1].get("timing") or {}
        previous_start = parse_sops_time(previous.get("external_started_at"))
        previous_finish = parse_sops_time(previous.get("external_finished_at"))
        if start and ((previous_start and start <= previous_start) or (previous_finish and start < previous_finish)):
            start = None
        if finish and previous_finish and finish <= previous_finish:
            finish = None
        if not start:
            # SOPS 可能保留任务级起点，仅重试节点有新起点。
            failed = {
                item["node_id"]
                for item in history[-1].get("attempts", [])
                if item.get("state") == SOPSTaskStatus.FAILED
            }
            starts = (
                parse_sops_time(item.get("start_time"))
                for item in iter_status_nodes(status)
                if item.get("id") in failed
            )
            start = min(
                (
                    value
                    for value in starts
                    if value
                    and (not previous_finish or value >= previous_finish)
                    and (not previous_start or value > previous_start)
                ),
                default=None,
            )
    return node.external_started_at or start, finish


def _duration_seconds(start, finish):
    """执行记录按整数秒排序，阶段耗时保留原始精度。"""
    if start and finish and start <= finish:
        return int((finish - start).total_seconds())
    return None


def sops_execution_times(node):
    """执行记录的开始、结束和排序耗时均取当前尝试。"""
    status = (node.process_result or {}).get("status") or {}
    start, finish = _attempt_times(node, status)
    return start, finish, _duration_seconds(start, finish)


def update_sops_timing(node: TicketNode, source: str) -> None:
    status = node.process_result.get("status") or {}
    start, finish, duration = sops_execution_times(node)
    node.duration = node.process_result["duration"] = duration
    if start:
        node.external_started_at = start
        node.sops_start_time = start.timestamp()
    elif node.sops_start_time is None and not node.process_result.get("retry_history"):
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
            "sync_source": SyncSource.UNKNOWN,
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
    start, finish = _attempt_times(node, status)
    source, reason = node.sync_source, node.terminal_reason
    if not reason and result in SOPSTaskStatus.get_finished_status():
        reason = "terminal" if task_id else "missing_id"
    if not reason and node.status == TicketNodeStatus.FINISHED and not task_id:
        reason = "missing_id"
    return {
        "external_id": task_id,
        "pa_id": node.pa_id,
        "result": result,
        "external_started_at": node.external_started_at or start,
        "external_finished_at": node.external_finished_at or finish,
        "local_finished_at": node.local_finished_at,
        "sync_source": source or (SyncSource.UNKNOWN if reason else None),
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
        recorded_finish = timing["external_finished_at"]
        for key in ("external_started_at", "external_finished_at", "local_finished_at"):
            if timing[key] and timing[key] > as_of:
                timing[key] = None
        start = timing["external_started_at"]
        finish = timing["external_finished_at"]
        local = timing["local_finished_at"]
        if recorded_local and not local:
            timing["sync_source"] = None
        # 有明确的未来完成时间时隐藏终态。历史审批即使没有时间，也保留工单快照中的结果。
        future_completion = (recorded_finish and not finish) or (recorded_local and not local and not finish)
        undated_task = stage["stage"] == RiskStatus.AUTO_PROCESS and not finish and not local
        if timing["terminal_reason"] and (future_completion or undated_task):
            timing["terminal_reason"] = timing["result"] = timing["sync_source"] = None
        terminal_reason = timing["terminal_reason"]
        if terminal_reason != "terminal":
            timing["external_finished_at"] = finish = None
        missing_reason = terminal_reason if terminal_reason != "terminal" else None
        _interval(timing, "external_duration", start, finish, reason=missing_reason, negative="reversed")
        _interval(timing, "sync_delay", finish, local, reason=missing_reason)
        stage["external"] = timing
