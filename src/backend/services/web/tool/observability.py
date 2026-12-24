"""APITool 的扫描与执行观测协议，只接收低基数生命周期快照。"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

from django.db import transaction

from core.monitor import Event, Metric, MetricDimension, MetricField
from services.web.tool.constants import (
    ToolExecutionMode,
    ToolExecutionSource,
    ToolExecutionStatus,
)

EXECUTION_TERMINAL_STATUSES = frozenset(
    (
        ToolExecutionStatus.SUCCEEDED,
        ToolExecutionStatus.FAILED,
        ToolExecutionStatus.TIMED_OUT,
        ToolExecutionStatus.SUBMIT_UNKNOWN,
    )
)


class APIToolScanMetric(Metric):
    documentation = "API 工具异步扫描心跳、运行耗时和投递结果"
    metric_fields = {
        "api_tool_scan_heartbeat": MetricField("每轮实际完成或失败的扫描记 1", "count"),
        "api_tool_scan_duration_ms": MetricField("从进入扫描到完成派发或发生异常的耗时", "ms"),
        "api_tool_scan_dispatched_count": MetricField("本轮已成功调用 Celery 投递的任务数", "count"),
        "api_tool_scan_dispatch_failed_count": MetricField("本轮 Celery 投递调用抛出异常的任务数", "count"),
        "api_tool_scan_oldest_due_ms": MetricField("扫描开始时本批最早一条 PROCESSING 记录的到期延迟，无记录为 0", "ms"),
    }
    dimension_fields = {
        "status": MetricDimension("扫描完成为 success，扫描异常退出为 failed，单条投递失败单独计数"),
    }


class APIToolExecutionTerminalMetric(Metric):
    documentation = "API 工具已提交的执行终态与总等待耗时"
    metric_fields = {
        "api_tool_execution_terminal_count": MetricField("样本中已提交的执行终态记录数", "count"),
        "api_tool_execution_total_duration_ms": MetricField("样本中各记录从创建到终态的毫秒数之和", "ms"),
    }
    dimension_fields = {
        "source": MetricDimension("执行来源，正式工具广场为 square，完整调试为 debug"),
        "execution_mode": MetricDimension("执行模式，固定为 sync 或 async"),
        "status": MetricDimension("执行终态，固定为 succeeded、failed、timed_out 或 submit_unknown"),
    }


class APIToolScanFailedEvent(Event):
    name = "api_tool_scan_failed"
    documentation = "API 工具扫描的数据库操作失败"
    labelnames = ["error_code"]


class APIToolStageMetric(Metric):
    documentation = "API 工具轮询结果和故障阶段"
    metric_fields = {"api_tool_stage_count": MetricField("被观测到的结果次数", "count")}
    dimension_fields = {
        "stage": MetricDimension("poll_outcome、snapshot_error 或 attachment_error"),
        "outcome": MetricDimension("当前阶段下的有限结果枚举"),
    }


_STAGE_OUTCOMES = {
    "poll_outcome": {
        "processing",
        "succeeded",
        "failed",
        "timed_out",
        "retryable_upstream_error",
        "task_soft_timeout",
        "transport_interrupted",
        "result_interrupted",
        "protocol_error",
    },
    "snapshot_error": {"failed"},
    "attachment_error": {"failed", "unverified"},
}


def report_execution_stage(stage, outcome, *, using=None):
    if outcome not in _STAGE_OUTCOMES.get(stage, ()):
        return

    def report():
        APIToolStageMetric(
            metrics={"api_tool_stage_count": 1}, dimension={"stage": stage, "outcome": outcome}
        ).async_report()

    if using is None:
        # 附件尝试在执行记录创建前就可能失败，不依赖数据库连接。
        report()
    else:
        transaction.on_commit(report, using=using, robust=True)


@dataclass(frozen=True, slots=True)
class ScanMetricSnapshot:
    status: Literal["success", "failed"]
    duration_ms: int
    dispatched_count: int
    dispatch_failed_count: int
    oldest_due_ms: int


@dataclass(frozen=True, slots=True)
class ExecutionTerminalSnapshot:
    source: str
    execution_mode: str
    status: str
    count: int
    total_duration_ms: int


def duration_ms(started_at: datetime, finished_at: datetime) -> int:
    return max(0, (finished_at - started_at) // timedelta(milliseconds=1))


def report_scan_finished(snapshot: ScanMetricSnapshot) -> None:
    APIToolScanMetric(
        metrics={
            "api_tool_scan_heartbeat": 1,
            "api_tool_scan_duration_ms": snapshot.duration_ms,
            "api_tool_scan_dispatched_count": snapshot.dispatched_count,
            "api_tool_scan_dispatch_failed_count": snapshot.dispatch_failed_count,
            "api_tool_scan_oldest_due_ms": snapshot.oldest_due_ms,
        },
        dimension={"status": snapshot.status},
    ).async_report()


def report_scan_database_error() -> None:
    event = APIToolScanFailedEvent(context={"error_code": "database_error"})
    if event.data_id and event.access_token:
        event.async_report()


def report_execution_terminals_on_commit(*snapshots: ExecutionTerminalSnapshot, using: str) -> None:
    """数据库提交后按批投递终态指标，回滚时丢弃本轮样本。"""

    def report() -> None:
        records = [
            {
                "metrics": {
                    "api_tool_execution_terminal_count": snapshot.count,
                    "api_tool_execution_total_duration_ms": snapshot.total_duration_ms,
                },
                "dimension": {
                    "source": snapshot.source,
                    "execution_mode": snapshot.execution_mode,
                    "status": snapshot.status,
                },
            }
            for snapshot in snapshots
            if snapshot.source in ToolExecutionSource.values
            and snapshot.execution_mode in ToolExecutionMode.values
            and snapshot.status in EXECUTION_TERMINAL_STATUSES
        ]
        if records:
            APIToolExecutionTerminalMetric(records=records).async_report()

    transaction.on_commit(report, using=using, robust=True)
