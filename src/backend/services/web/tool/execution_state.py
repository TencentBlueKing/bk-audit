"""集中工具执行记录的状态、调度时间及事务内发布。"""
from collections import Counter
from datetime import timedelta
from typing import TYPE_CHECKING

from django.conf import settings
from django.db import transaction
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
    return bool(
        _active_execution(execution, ToolExecutionStatus.PROCESSING).update(
            context_data={**execution.context_data, "last_poll": stage},
            next_poll_at=_next_poll_at(execution, now, interval),
            updated_at=now,
        )
    )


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
        if result_kind is not None:
            values["context_data"] = {**record.context_data, "result_kind": result_kind}
        active.using(database).update(**values)
        if pending_files is not None:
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


def converge_abandoned_submissions(due, now):
    """收敛全部到期回执，只有赢得数据库写入的扫描记录终态。"""
    submitting = due.filter(status=ToolExecutionStatus.SUBMITTING)
    candidates = submitting.select_for_update().order_by("next_poll_at", "pk").values_list("pk", "source", "created_at")
    database = candidates.db
    submitting = submitting.using(database)
    candidates = candidates.using(database)
    counts: Counter[str] = Counter()
    durations: Counter[str] = Counter()
    batch_size = max(1, settings.API_TOOL_POLL_SCAN_BATCH)
    status = ToolExecutionStatus.SUBMIT_UNKNOWN
    values = _terminal_fields(status, now=now)
    with transaction.atomic(using=database):
        # 逐批锁定并更新明确的 PK，避免 READ COMMITTED 下把未读到的并发记录计入本批。
        # 派发上限只限制每条 SQL 的规模。所有回执仍在同一事务收敛，迟到的回执不能恢复轮询。
        while candidates_batch := list(candidates[:batch_size]):
            submitting.filter(pk__in=[pk for pk, _, _ in candidates_batch]).update(**values)
            for _, source, created_at in candidates_batch:
                counts[source] += 1
                durations[source] += duration_ms(created_at, now)
        if counts:
            snapshots = (
                ExecutionTerminalSnapshot(
                    source=source,
                    execution_mode=ToolExecutionMode.ASYNC,
                    status=status,
                    count=count,
                    total_duration_ms=durations[source],
                )
                for source, count in counts.items()
            )
            report_execution_terminals_on_commit(*snapshots, using=database)
