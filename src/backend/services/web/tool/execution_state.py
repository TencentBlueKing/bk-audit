"""集中工具执行记录的状态、调度时间及事务内发布。"""
from collections import Counter
from datetime import timedelta
from typing import TYPE_CHECKING
from uuid import uuid4

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from django.utils.translation import gettext

from core.models import get_request_username
from services.web.tool.constants import (
    ToolExecutionMode,
    ToolExecutionStatus,
    ToolExecutionTaskType,
)
from services.web.tool.models import ToolExecution
from services.web.tool.observability import (
    ExecutionTerminalSnapshot,
    duration_ms,
    report_execution_terminals_on_commit,
)

if TYPE_CHECKING:
    from services.web.tool.executions import PendingAttachments


_POLL_DISPATCH = "poll_dispatch"
_TERMINAL_TRANSITIONS = {
    ToolExecutionStatus.SUBMITTING: {ToolExecutionStatus.FAILED, ToolExecutionStatus.SUBMIT_UNKNOWN},
    ToolExecutionStatus.PROCESSING: {
        ToolExecutionStatus.SUCCEEDED,
        ToolExecutionStatus.FAILED,
        ToolExecutionStatus.TIMED_OUT,
    },
}


def _active_execution(execution, expected):
    return ToolExecution.objects.filter(pk=execution.pk, status=expected)


def _next_poll_at(execution, now, interval):
    return min(execution.deadline_at, now + timedelta(seconds=interval))


def accept_submission(execution, *, encrypted_snapshot, interval):
    """扫描已收敛的提交不会因迟到回执而恢复轮询。"""
    now = timezone.now()
    return bool(
        _active_execution(execution, ToolExecutionStatus.SUBMITTING).update(
            status=ToolExecutionStatus.PROCESSING,
            updated_at=now,
            next_poll_at=_next_poll_at(execution, now, interval),
            context_data={**execution.context_data, "poll_snapshot": encrypted_snapshot},
        )
    )


def reschedule_poll(execution, *, now, interval, stage):
    context = execution.context_data.copy()
    context["poll"] = {**context.get("poll", {}), "outcome": stage}
    context.pop("last_poll", None)
    context.pop(_POLL_DISPATCH, None)
    return bool(
        _active_execution(execution, ToolExecutionStatus.PROCESSING).update(
            context_data=context,
            next_poll_at=_next_poll_at(execution, now, interval),
            updated_at=now,
        )
    )


def processing_polls():
    return ToolExecution.objects.filter(
        task_type=ToolExecutionTaskType.API_TOOL,
        execution_mode=ToolExecutionMode.ASYNC,
        status=ToolExecutionStatus.PROCESSING,
    )


def dispatched_poll(execution_id, now):
    # 新租约允许 Worker 在到期前接单。滚动升级中的旧 Beat 消息仍可从原到期时间进入。
    execution = processing_polls().filter(pk=execution_id).first()
    if execution is not None and execution.next_poll_at is not None:
        dispatch = execution.context_data.get(_POLL_DISPATCH, {})
        if execution.next_poll_at <= now or dispatch.get("until") == execution.next_poll_at.isoformat():
            return execution
    return None


def claim_poll_dispatch(execution_id, due_at, now):
    active = processing_polls().filter(pk=execution_id, next_poll_at=due_at, deadline_at__gt=now)
    record = active.values("context_data", "deadline_at").first()
    if record is None:
        return None
    # 保持消息仅携带执行 ID，独立的 token 用于识别投递失败时仍属于这次派发的租约。
    token = uuid4().hex
    lease_end = min(record["deadline_at"], now + timedelta(seconds=3 * settings.API_TOOL_POLL_SCAN_INTERVAL))
    context = {**record["context_data"], _POLL_DISPATCH: {"token": token, "until": lease_end.isoformat()}}
    if active.update(next_poll_at=lease_end, context_data=context):
        return lease_end, token
    return None


def restore_poll_dispatch(execution_id, due_at, lease):
    lease_end, token = lease
    active = processing_polls().filter(
        pk=execution_id, next_poll_at=lease_end, **{f"context_data__{_POLL_DISPATCH}__token": token}
    )
    context = active.values_list("context_data", flat=True).first()
    if context is not None:
        context.pop(_POLL_DISPATCH)
        active.update(next_poll_at=due_at, context_data=context)


def _terminal_fields(status, *, now, message=""):
    if status == ToolExecutionStatus.SUBMIT_UNKNOWN:
        message = gettext("没有取得可用于轮询的受理回执")
    return {"status": status, "message": message, "next_poll_at": None, "finished_at": now, "updated_at": now}


def finish_execution(
    execution,
    status,
    *,
    message="",
    result=None,
    pending_files: "PendingAttachments | None" = None,
    result_kind=None,
    expected=ToolExecutionStatus.PROCESSING,
):
    """锁住仍处于预期状态的记录，原子发布终态及完整附件清单。"""
    if status not in _TERMINAL_TRANSITIONS.get(expected, ()):
        return False
    active = _active_execution(execution, expected).select_for_update()
    database = active.db
    with transaction.atomic(using=database):
        # 其他 Worker 也可能完成了上传。只让赢得终态的 Worker 发布附件。
        record = active.using(database).first()
        if record is None:
            return False
        now = timezone.now()
        values = _terminal_fields(status, now=now, message=message)
        operator = get_request_username()
        values.update(output_data=result, updated_by=operator)
        if not record.created_by:
            values["created_by"] = operator
        # 只合并本轮的排查信息，避免用 Worker 读到的旧租约覆盖数据库当前上下文。
        context = record.context_data
        for stage in ("submit", "poll"):
            if stage in execution.context_data:
                context[stage] = execution.context_data[stage]
        if result_kind is not None:
            context["result_kind"] = result_kind
        context.pop(_POLL_DISPATCH, None)
        context.pop("last_poll", None)
        values["context_data"] = context
        active.using(database).update(**values)
        if pending_files is not None and status == ToolExecutionStatus.SUCCEEDED:
            pending_files.publish(using=database)
        if record.task_type == ToolExecutionTaskType.API_TOOL:
            report_execution_terminals_on_commit(
                ExecutionTerminalSnapshot(
                    source=record.source,
                    execution_mode=record.execution_mode,
                    status=status,
                    count=1,
                    total_duration_ms=duration_ms(record.created_at, now),
                ),
                using=database,
            )
    return True


def sync_recovery_window():
    # 请求结束后还可能在转存附件、提交终态。额外宽限只用于失联恢复，不延长 HTTP 超时。
    return timedelta(seconds=settings.API_TOOL_EXECUTE_DEFAULT_TIMEOUT, minutes=10)


def converge_abandoned_submissions(now):
    """收敛未取得回执的提交，不触发重发。"""
    submitting = ToolExecution.objects.filter(
        task_type=ToolExecutionTaskType.API_TOOL,
        execution_mode=ToolExecutionMode.ASYNC,
        status=ToolExecutionStatus.SUBMITTING,
        next_poll_at__lte=now,
    )
    _converge_in_batches(submitting, ToolExecutionStatus.SUBMIT_UNKNOWN, now, mode=ToolExecutionMode.ASYNC)


def converge_expired_executions(now):
    # 截止时刻由数据库收敛，积压中的过期任务无需继续占用队列。
    expired = Q(deadline_at__lte=now) | Q(deadline_at__isnull=True, next_poll_at__lte=now)
    _converge_in_batches(
        processing_polls().filter(expired),
        ToolExecutionStatus.TIMED_OUT,
        now,
        mode=ToolExecutionMode.ASYNC,
        message=gettext("等待上游任务超时"),
    )

    # 软删只隐藏历史，仍需结束失联的同步执行，避免孤儿附件一直被视为在途。
    # 仅旧记录缺少截止时间，按创建时间补算同一个宽限窗口。
    abandoned = ToolExecution._base_manager.filter(
        Q(deadline_at__lte=now) | Q(deadline_at__isnull=True, created_at__lte=now - sync_recovery_window()),
        task_type=ToolExecutionTaskType.API_TOOL,
        execution_mode=ToolExecutionMode.SYNC,
        status=ToolExecutionStatus.PROCESSING,
    )
    _converge_in_batches(
        abandoned,
        ToolExecutionStatus.TIMED_OUT,
        now,
        mode=ToolExecutionMode.SYNC,
        message=gettext("本地执行超时，上游结果未知"),
    )


def _converge_in_batches(active, status, now, *, mode, message=""):
    candidates = active.select_for_update().order_by("next_poll_at", "pk").values_list("pk", "source", "created_at")
    database = candidates.db
    active = active.using(database)
    candidates = candidates.using(database)
    batch_size = max(1, settings.API_TOOL_POLL_SCAN_BATCH)
    values = _terminal_fields(status, now=now, message=message)
    while True:
        with transaction.atomic(using=database):
            # 每批只锁定即将更新的记录，提交后释放行锁并上报这批终态。
            candidates_batch = list(candidates[:batch_size])
            if not candidates_batch:
                return
            active.filter(pk__in=[pk for pk, _, _ in candidates_batch]).update(**values)
            counts: Counter[str] = Counter()
            durations: Counter[str] = Counter()
            for _, source, created_at in candidates_batch:
                counts[source] += 1
                durations[source] += duration_ms(created_at, now)
            snapshots = (
                ExecutionTerminalSnapshot(
                    source=source,
                    execution_mode=mode,
                    status=status,
                    count=count,
                    total_duration_ms=durations[source],
                )
                for source, count in counts.items()
            )
            report_execution_terminals_on_commit(*snapshots, using=database)
