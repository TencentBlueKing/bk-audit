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
an "AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
See the License for the specific language governing permissions and
limitations under the License.
We undertake not to change the open source license (MIT license) applicable
to the current version of the project delivered to anyone in the future.
"""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from datetime import timezone as dt_timezone
from itertools import islice
from math import ceil

from django.db import transaction
from django.db.models import Case, OuterRef, Q, Subquery, When
from django.utils import timezone

from apps.itsm.constants import TicketStatus
from apps.sops.constants import SOPSTaskStatus
from services.web.risk.constants import ItsmVersion, RiskStageSyncMethod
from services.web.risk.models import Risk, TicketNode
from services.web.risk.observability import trace_flow_node
from services.web.risk.utils import (
    get_execution_round,
    iter_status_nodes,
    parse_sops_time,
    resolve_task_finish_raw,
    resolve_task_start_raw,
)

STAGES = {"ForApprove": "approval", "AutoProcess": "auto"}
FLOW_ACTIONS = ("ForApprove", "AutoProcess", "CloseRisk", "ReOpen")


@dataclass
class StageInterval:
    stage: str
    started_at: datetime | None
    ended_at: datetime | None
    interrupted: bool = False
    sync_method: str = ""

    @property
    def duration_seconds(self) -> float | None:
        if self.started_at and self.ended_at and self.ended_at >= self.started_at:
            return (self.ended_at - self.started_at).total_seconds()
        return None


def record_confirmation(node_id, confirmed_at: datetime, method: str) -> bool:
    """首次确认时间与来源一起写入。并发回调或轮询只有第一次能更新"""
    if method not in RiskStageSyncMethod.values:
        method = str(RiskStageSyncMethod.UNKNOWN)
    return bool(
        TicketNode.objects.filter(pk=node_id, action__in=STAGES, is_test=False, first_confirmed_at__isnull=True).update(
            first_confirmed_at=confirmed_at, sync_method=method
        )
    )


def record_approval_result(node: TicketNode, method: str) -> None:
    """记录首次审批终态。V4 复用详情回包，V3 在提交后补查工单时间"""
    if node.is_test:
        return
    result = node.process_result
    status = result.get("status") or {}
    current_status = status.get("current_status")
    if current_status not in TicketStatus.get_finished_status():
        return
    first = record_confirmation(node.pk, node.last_synced_at, method)
    if current_status not in (TicketStatus.FINISHED, TicketStatus.FAILED):
        return
    if node.itsm_version == ItsmVersion.V4:
        save_approval_times(node.pk, parse_sops_time(status.get("created_at")), parse_sops_time(status.get("end_at")))
        return
    sn = (result.get("ticket") or {}).get("sn")
    if first and sn:
        from services.web.risk.tasks import fetch_approval_times

        transaction.on_commit(
            lambda: fetch_approval_times.delay(node_id=str(node.pk), sn=sn, current_status=current_status), robust=True
        )


def save_approval_times(node_id, started_at: datetime | None, finished_at: datetime | None) -> bool:
    """保留首次取得的时间，返回起止时间是否均已补齐。"""
    if not started_at and not finished_at:
        return False
    with transaction.atomic():
        node = TicketNode.objects.select_for_update().get(pk=node_id, action="ForApprove", is_test=False)
        trace_flow_node(node)
        result = node.process_result
        changed = False
        for key, value in (("external_started_at", started_at), ("external_finished_at", finished_at)):
            if value and not result.get(key):
                result[key] = value.isoformat()
                changed = True
        if changed:
            node.last_synced_at = timezone.now()
            node.save(update_fields=["process_result", "last_synced_at"])
        return bool(result.get("external_started_at") and result.get("external_finished_at"))


def flow_nodes(risk_ids):
    return (
        TicketNode.objects.filter(risk_id__in=risk_ids, action__in=FLOW_ACTIONS, is_test=False)
        .only(
            "risk_id",
            "action",
            "timestamp",
            "first_confirmed_at",
            "process_result",
            "extra",
            "sync_method",
            "duration",
        )
        .order_by("risk_id", "timestamp", "id")
    )


def interrupted_at_close(node, closed_at: datetime) -> bool:
    """判断关单是否截断了此前的审批或自动处理"""
    if node.first_confirmed_at and node.first_confirmed_at > closed_at:
        return True
    status = node.process_result.get("status") or {}
    if node.action == "ForApprove":
        return status.get("current_status") not in (TicketStatus.FINISHED, TicketStatus.FAILED)
    return status.get("state") not in (SOPSTaskStatus.FINISHED, SOPSTaskStatus.FAILED)


def sops_intervals(node, auto_closed_at):
    """只使用最新一轮的外部时间。重试时任务级开始时间仍可能是首次执行时间。"""
    result = node.process_result
    status = result.get("status") or {}
    if status.get("state") not in (SOPSTaskStatus.FINISHED, SOPSTaskStatus.FAILED):
        return
    confirmed = node.first_confirmed_at
    finish = parse_sops_time(resolve_task_finish_raw(status))
    if get_execution_round(result) > 1:
        # 旧记录只有保护期起点。新记录按本轮实际重试的节点筛选，避免混入上一轮。
        retry_times = result.get("retry_started_at_by_node")
        retry_at = min(retry_times.values()) if retry_times else result.get("last_retry_at")
        starts = []
        for child in iter_status_nodes(status):
            requested_at = retry_times.get(str(child.get("id"))) if retry_times else retry_at
            if not requested_at:
                continue
            child_start = parse_sops_time(child.get("start_time"))
            if not child_start:
                continue
            # SOPS 只返回秒时，不能用本地请求的毫秒部分排除同一秒启动的节点。
            if not child_start.microsecond:
                requested_at = int(requested_at)
            if child_start.timestamp() >= requested_at:
                starts.append(child_start)
        start = min(starts, default=None)
        if not retry_at or (finish and finish.timestamp() < int(retry_at)):
            finish = None
    else:
        start = parse_sops_time(resolve_task_start_raw(status))
        if not start and finish and node.duration is not None:
            start = finish - timedelta(seconds=node.duration)
    if finish and (not confirmed or finish <= confirmed):
        yield StageInterval("execution", start, finish)
        if confirmed:
            yield StageInterval("sync", finish, confirmed, sync_method=node.sync_method)
        if auto_closed_at:
            yield StageInterval("auto_close", finish, auto_closed_at)
    if auto_closed_at and confirmed:
        yield StageInterval("wait_close", confirmed, auto_closed_at)


def approval_intervals(node):
    status = (node.process_result.get("status") or {}).get("current_status")
    if status not in (TicketStatus.FINISHED, TicketStatus.FAILED):
        return
    start = parse_sops_time(node.process_result.get("external_started_at"))
    finish = parse_sops_time(node.process_result.get("external_finished_at"))
    confirmed = node.first_confirmed_at
    if finish and (not confirmed or finish <= confirmed):
        yield StageInterval("approval_external", start, finish)
        if confirmed:
            yield StageInterval("approval_sync", finish, confirmed, sync_method=node.sync_method)


def intervals(risk, nodes):
    """按有效节点顺序切分停留区间，每个节点的写入时间也是上一阶段的结束时间"""
    yield StageInterval("dispatch", risk.event_time, risk.dispatched_at)
    stage, start, previous = "new_risk", risk.dispatched_at, None
    for node in nodes:
        at = datetime.fromtimestamp(node.timestamp, tz=dt_timezone.utc)
        closing = node.action == "CloseRisk"
        if start:
            interrupted = bool(closing and previous and interrupted_at_close(previous, at))
            yield StageInterval(stage, start, at, interrupted)
            if stage == "auto" and not interrupted:
                auto_closed_at = at if closing and node.extra.get("auto_close") else None
                yield from sops_intervals(previous, auto_closed_at)
            elif stage == "approval" and not interrupted:
                yield from approval_intervals(previous)
        if closing:
            # 关单只结束当前一轮，关闭期间不计时，直到明确重开。
            stage, start, previous = None, None, None
            continue
        if node.action == "ReOpen":
            stage, start, previous = "manual_wait", at, None
            continue
        if stage is None:
            continue
        stage, start, previous = STAGES[node.action], at, node
        if stage == "auto":
            for previous_round in node.process_result.get("retry_history") or []:
                handoff = parse_sops_time(previous_round.get("manual_handoff_at"))
                if not handoff:
                    continue
                resumed = datetime.fromtimestamp(previous_round["resumed_at"], tz=dt_timezone.utc)
                yield StageInterval("auto", start, handoff)
                yield StageInterval("wait_handoff", parse_sops_time(previous_round.get("first_confirmed_at")), handoff)
                yield StageInterval("manual_wait", handoff, resumed)
                start = resumed
            handoff = parse_sops_time(node.process_result.get("manual_handoff_at"))
            if handoff:
                yield StageInterval("auto", start, handoff)
                yield from sops_intervals(node, None)
                yield StageInterval("wait_handoff", node.first_confirmed_at, handoff)
                stage, start, previous = "manual_wait", handoff, None
    if start:
        yield StageInterval(stage, start, None)
        if stage == "auto":
            yield from sops_intervals(previous, None)
        elif stage == "approval":
            yield from approval_intervals(previous)


def day_start(day: date) -> datetime:
    return timezone.make_aware(datetime.combine(day, time.min), timezone.get_default_timezone())


def stage_candidates(start, stop):
    # 阶段可能在统计窗口之前开始，按派发或后续节点的时间找候选单据。
    nodes = TicketNode.objects.filter(action__in=FLOW_ACTIONS, is_test=False).filter(
        Q(timestamp__gte=start.timestamp(), timestamp__lt=stop.timestamp())
        # 外部结束可能早于首次确认，跨午夜时仍需找到对应节点。
        | Q(action__in=STAGES, timestamp__lt=stop.timestamp(), first_confirmed_at__gte=start)
        # 最新重试可能晚于窗口，早期轮次的转人工和恢复时间仍可能落在窗口内。
        | Q(
            action="AutoProcess",
            timestamp__lt=start.timestamp(),
            process_result__last_retry_at__gte=start.timestamp(),
        )
        # 终态确认和转人工可能跨天，转人工当日也可能还没有下一个节点。
        | Q(
            action="AutoProcess",
            timestamp__lt=start.timestamp(),
            process_result__manual_handoff_at__gte=start.isoformat(),
            process_result__manual_handoff_at__lt=stop.isoformat(),
        )
    )
    return Risk.objects.filter(
        Q(dispatched_at__gte=start, dispatched_at__lt=stop) | Q(risk_id__in=nodes.values("risk_id"))
    )


def late_stage_days(start, stop):
    """找出两次日报之间补齐的旧区间，按策略和结束日去重。"""
    # 详情迟到时，自动关单可能与执行、确认分属不同日期。只看紧接套餐的流转节点。
    next_node = (
        TicketNode.objects.filter(risk_id=OuterRef("risk_id"), action__in=FLOW_ACTIONS, is_test=False)
        .filter(Q(timestamp__gt=OuterRef("timestamp")) | Q(timestamp=OuterRef("timestamp"), id__gt=OuterRef("id")))
        .order_by("timestamp", "id")
        .annotate(closed_at=Case(When(action="CloseRisk", extra__auto_close=True, then="timestamp")))
    )
    nodes = (
        TicketNode.objects.filter(
            action__in=STAGES,
            is_test=False,
            timestamp__lt=start.timestamp(),
            last_synced_at__gte=start + timedelta(hours=1),
            last_synced_at__lt=stop + timedelta(hours=1),
        )
        .annotate(
            strategy_id=Subquery(Risk.objects.filter(risk_id=OuterRef("risk_id")).values("strategy_id")),
            auto_closed_at=Subquery(next_node.values("closed_at")[:1]),
        )
        .only("action", "process_result", "duration", "first_confirmed_at", "sync_method")
        .order_by()
    )
    affected = set()
    for node in nodes.iterator():
        closed_at = datetime.fromtimestamp(node.auto_closed_at, tz=dt_timezone.utc) if node.auto_closed_at else None
        rows = sops_intervals(node, closed_at) if node.action == "AutoProcess" else approval_intervals(node)
        for row in rows:
            if node.strategy_id is not None and row.duration_seconds is not None and row.ended_at < start:
                affected.add((timezone.localdate(row.ended_at), node.strategy_id))
    return affected


def summary(strategy_id: int, start_date: date, end_date: date):
    """按阶段结束日汇总，日期范围包含首尾两天"""
    start, stop = day_start(start_date), day_start(end_date + timedelta(days=1))
    return summarize_stages(stage_candidates(start, stop), strategy_id, start, stop)


def summarize_stages(risks, strategy_id: int, start: datetime, stop: datetime):
    risks = risks.filter(strategy_id=strategy_id).only("risk_id", "event_time", "dispatched_at").iterator()
    samples: dict[tuple[str, str], list[float]] = defaultdict(list)
    samples["dispatch", ""] = []
    while batch := list(islice(risks, 200)):
        nodes = defaultdict(list)
        for node in flow_nodes([risk.risk_id for risk in batch]):
            nodes[node.risk_id].append(node)
        for risk in batch:
            for row in intervals(risk, nodes[risk.risk_id]):
                if row.interrupted or not row.ended_at or not start <= row.ended_at < stop:
                    continue
                seconds = row.duration_seconds
                if seconds is not None:
                    samples[row.stage, row.sync_method].append(seconds)
    result = []
    for (stage, method), values in samples.items():
        values.sort()
        count = len(values)
        result.append(
            {
                "stage": stage,
                **({"sync_method": method} if method else {}),
                "count": count,
                **{f"p{p}": values[ceil(count * p / 100) - 1] if count else None for p in (50, 90, 95, 99)},
            }
        )
    return result
