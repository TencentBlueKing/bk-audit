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

风险建单、流转阶段耗时、异常存量和任务追溯指标。
"""

import logging
import time
from collections import Counter

from celery import Task, current_task
from django.conf import settings
from django.core.cache import cache
from django_redis import get_redis_connection
from rest_framework.settings import api_settings

from core.monitor import Metric, MetricDimension, MetricField
from services.web.risk.constants import (
    RISK_EVENT_INVALID_FIELD_PREFIX,
    RISK_EVENT_UNKNOWN_STRATEGY,
    RiskEventDropReason,
    RiskStageSyncMethod,
)
from services.web.risk.utils import get_execution_round

logger = logging.getLogger("celery")
_HEADER = "risk_flow_trace"


def _accepted(response):
    # 蓝鲸成功响应的 data 可以为空，此时代理返回 {"results": [None]}。
    return (
        isinstance(response, dict)
        and response.get("results")
        and all(
            item is not False and (not isinstance(item, dict) or item.get("result") is not False)
            for item in response["results"]
        )
    )


class RiskFlowBatch:
    """按任务记录扫描结果和接口确认的分组数，重试只计一次。"""

    def __init__(self, name):
        self.name = name
        self.expected = self.reported = 0
        self.samples = 0

    def __enter__(self):
        return self

    def send(self, metric, count_field, attempts=1):
        self.expected += len(metric.records)
        self.samples += sum(row["metrics"][count_field] for row in metric.records)
        for _ in range(attempts):
            if _accepted(metric.report()):
                self.reported += len(metric.records)
                return True
        return False

    def __exit__(self, exc_type, exc_value, traceback):
        task_id = getattr(getattr(current_task, "request", None), "id", None)
        if exc_type is not None:
            logger.exception("[RiskFlowBatch] scan interrupted, batch=%s, task_id=%s", self.name, task_id)
            return
        result = "accepted" if self.expected else "skipped"
        if self.expected != self.reported:
            result = "failed"
        logger.log(
            logging.ERROR if result == "failed" else logging.INFO,
            "[RiskFlowBatch] scan complete, batch=%s, task_id=%s, samples=%s, groups=%s, accepted=%s, report=%s",
            self.name,
            task_id,
            self.samples,
            self.expected,
            self.reported,
            result,
        )


class RiskStageTimingMetric(Metric):
    """风险单阶段耗时统计：按策略、阶段聚合，只有同步延迟按同步方式分组。"""

    documentation = "风险单阶段耗时分布（有效样本数 / P50 / P90 / P95 / P99）"
    metric_fields = {
        "risk_stage_duration_count": MetricField(documentation="统计期间内该阶段起止时间有效的样本数，每段计一次", unit="count"),
        "risk_stage_duration_p50_seconds": MetricField(documentation="该阶段耗时的第 50 百分位数（P50）", unit="s"),
        "risk_stage_duration_p90_seconds": MetricField(documentation="该阶段耗时的第 90 百分位数（P90）", unit="s"),
        "risk_stage_duration_p95_seconds": MetricField(documentation="该阶段耗时的第 95 百分位数（P95）", unit="s"),
        "risk_stage_duration_p99_seconds": MetricField(documentation="该阶段耗时的第 99 百分位数（P99）", unit="s"),
    }
    dimension_fields = {
        "strategy_id": MetricDimension(documentation="产生风险单的策略 ID"),
        "stat_date": MetricDimension(documentation="阶段结束日期（北京时间，YYYY-MM-DD）"),
        "stage": MetricDimension(
            documentation="dispatch 派发延迟，new_risk 派发后等待，approval 审批停留，auto 自动处理停留，"
            "execution SOPS 执行，sync 执行同步延迟，wait_close 确认后等待自动关单，manual_wait 转人工或重开后等待，"
            "auto_close SOPS 结束到自动关单，wait_handoff 确认后等待转人工，"
            "approval_external ITSM 审批耗时，approval_sync 审批同步延迟"
        ),
        "sync_method": MetricDimension(documentation="同步方式：首次确认外部任务或工单结束的途径，非同步延迟阶段为空字符串"),
    }


class RiskFlowTaskMetric(Metric):
    """各来源的任务投递、启动和完成量，以及各阶段的累计耗时。"""

    documentation = "风险流转任务追溯"
    metric_fields = {
        "risk_flow_task_count": MetricField("本批次任务次数", "count"),
        "risk_flow_task_duration_ms": MetricField("本批次累计耗时，启动阶段按计划时间计算", "ms"),
    }
    dimension_fields = {
        "task": MetricDimension("任务名称"),
        "source": MetricDimension("任务来源"),
        "phase": MetricDimension("published 投递，started 启动，completed 完成"),
        "schedule": MetricDimension("immediate 即时，delayed 延迟"),
        "outcome": MetricDimension("任务阶段结果，区分查询失败和套餐执行失败"),
    }


def _source(task, kwargs):
    if task == "sync_one_auto_result":
        method = kwargs.get("sync_method", "poll")
        return method if method in RiskStageSyncMethod.values else "unknown"
    if task == "apply_sops_task_callback":
        return "callback"
    if task in ("refresh_auto_process_detail", "fetch_approval_times"):
        return "detail"
    parent = getattr(current_task, "name", "").rsplit(".", 1)[-1]
    return {
        "process_risk_ticket": "scan",
        "process_one_risk": "chain",
        "sync_one_auto_result": "sync",
        "apply_sops_task_callback": "callback",
    }.get(parent, "direct")


def _record(trace, phase, outcome, elapsed_ms):
    # 只在 Redis 汇总有限维度，避免逐任务投递监控消息。
    try:
        key = cache.make_key("risk:flow_task_metrics")
        group = "|".join((trace["task"], trace["source"], phase, trace["schedule"], outcome))
        with get_redis_connection("redis").pipeline() as pipe:
            pipe.hincrby(key, group + "|count", 1)
            pipe.hincrby(key, group + "|duration", elapsed_ms)
            pipe.expire(key, 86400)
            pipe.execute()
    except Exception:  # NOCC:broad-except(监控故障不影响风险流转)
        logger.exception("[RiskFlowTask] metric accumulation failed")


def flush_task_metrics():
    with RiskFlowBatch("flow_task") as batch:
        records = _collect_task_metrics()
        if records:
            batch.send(RiskFlowTaskMetric(records=records), "risk_flow_task_count")


def _collect_task_metrics():
    """原子取出各实例的累计值，下一批从零开始。"""
    key = cache.make_key("risk:flow_task_metrics")
    with get_redis_connection("redis").pipeline() as pipe:
        values, _ = pipe.hgetall(key).delete(key).execute()
    records = []
    for field, count in values.items():
        if not field.endswith(b"|count"):
            continue
        group = field[:-6]
        task, source, phase, schedule, outcome = group.decode().split("|")
        records.append(
            {
                "dimension": dict(task=task, source=source, phase=phase, schedule=schedule, outcome=outcome),
                "metrics": {
                    "risk_flow_task_count": int(count),
                    "risk_flow_task_duration_ms": int(values[group + b"|duration"]),
                },
            }
        )
    return records


class RiskFlowTask(Task):
    """用消息头传递投递时间和计划时间，直接调用不产生队列样本。"""

    abstract = True

    def apply_async(self, args=None, kwargs=None, **options):
        if not settings.LOG_EXPORT_STATUS_DATA_ID or not settings.LOG_EXPORT_STATUS_ACCESS_TOKEN:
            return super().apply_async(args=args, kwargs=kwargs, **options)
        task = self.name.rsplit(".", 1)[-1]
        delay = options.get("countdown") or 0
        sent_at = time.time()
        trace = {
            "task": task,
            "source": _source(task, kwargs or {}),
            "schedule": "delayed" if delay else "immediate",
            "due_at": sent_at + delay,
        }
        options["headers"] = {**(options.get("headers") or {}), _HEADER: trace}
        started = time.perf_counter()
        try:
            result = super().apply_async(args=args, kwargs=kwargs, **options)
        except Exception:
            _record(trace, "published", "failed", round((time.perf_counter() - started) * 1000))
            raise
        _record(trace, "published", "success", round((time.perf_counter() - started) * 1000))
        if task == "process_one_risk":
            logger.info(
                "[RiskFlowTask] published risk_id=%s node_id=%s task_id=%s source=%s",
                (kwargs or {}).get("risk_id"),
                (kwargs or {}).get("trigger_node_id"),
                result.id,
                trace["source"],
            )
        return result

    def before_start(self, task_id, args, kwargs):
        trace = (self.request.headers or {}).get(_HEADER)
        if not trace:
            return
        self.request.flow_started = time.perf_counter()
        self.request.flow_context = {
            "risk_id": kwargs.get("risk_id", ""),
            "node_id": kwargs.get("node_id") or kwargs.get("trigger_node_id") or "",
            "round": kwargs.get("execution_round"),
            "external_id": "",
        }
        self.request.flow_outcome = "success"
        wait_ms = max(0, round((time.time() - trace["due_at"]) * 1000))
        self.request.flow_wait_ms = wait_ms
        _record(trace, "started", "success", wait_ms)

    def after_return(self, status, retval, task_id, args, kwargs, einfo):
        if not hasattr(self.request, "flow_started"):
            return
        trace = self.request.headers[_HEADER]
        elapsed = int((time.perf_counter() - self.request.flow_started) * 1000)
        outcome = self.request.flow_outcome
        if status != "SUCCESS" and outcome == "success":
            outcome = "failed"
        _record(trace, "completed", outcome, elapsed)
        context = self.request.flow_context
        logger.info(
            "[RiskFlowTask] risk_id=%s node_id=%s execution_round=%s external_id=%s task_id=%s "
            "task=%s source=%s schedule=%s wait_ms=%s outcome=%s elapsed_ms=%s",
            context["risk_id"],
            context["node_id"],
            context["round"],
            context["external_id"],
            task_id,
            trace["task"],
            trace["source"],
            trace["schedule"],
            self.request.flow_wait_ms,
            outcome,
            elapsed,
        )


def trace_flow_node(node):
    """复用业务已读取的节点，避免为追溯增加查询。"""
    request = getattr(current_task, "request", None)
    if not hasattr(request, "flow_context"):
        return
    result = node.process_result or {}
    ticket = result.get("ticket") or {}
    if node.action not in ("ForApprove", "AutoProcess"):
        return
    request.flow_context.update(
        risk_id=node.risk_id,
        node_id=str(node.pk),
        round=get_execution_round(result),
        external_id=(result.get("task") or {}).get("task_id") or ticket.get("id") or ticket.get("sn") or "",
    )


def mark_flow_outcome(outcome):
    request = getattr(current_task, "request", None)
    if hasattr(request, "flow_outcome"):
        request.flow_outcome = outcome


class RiskFlowAnomalyMetric(Metric):
    """风险流转异常存量，每次扫描按原因上报节点数和去重风险单数。"""

    documentation = "风险流转异常存量"
    metric_fields = {
        "risk_flow_anomaly_node_count": MetricField(documentation="当前异常节点数", unit="count"),
        "risk_flow_anomaly_risk_count": MetricField(documentation="当前涉及的去重风险单数", unit="count"),
    }
    dimension_fields = {
        "reason": MetricDimension(documentation="sync_failed 连续同步失败，sync_stale 长期未同步成功，flow_pending 终态已回写但风险未推进"),
    }


class RiskEventProcessMetric(Metric):
    """风险事件处理结果计数：按策略、处理结果、失败原因聚合。"""

    documentation = "风险事件建单处理量（新增 / 更新 / 丢弃 / 跳过 / 异常）"
    metric_fields = {
        "risk_event_process_count": MetricField(documentation="本批次内处理的事件条数，每处理一条加 1", unit="count"),
    }
    dimension_fields = {
        "strategy_id": MetricDimension(documentation="产生事件的策略 ID，事件里取不到时为 unknown"),
        "result": MetricDimension(documentation="处理结果：CREATED / UPDATED / DROPPED / SKIPPED / FAILED"),
        "reason": MetricDimension(documentation="丢弃或异常原因的固定枚举值，成功时为空字符串"),
    }


def build_invalid_reason(errors: dict) -> str:
    """把序列化器的校验错误收敛成固定的原因值。

    能定位到字段时返回「invalid_field.」加字段名（多个字段按名字排序后用 + 连接），
    只有非字段错误时返回 invalid_event；报错原文不进入维度。
    """

    fields = sorted(key for key in errors if key != api_settings.NON_FIELD_ERRORS_KEY)
    if fields:
        return RISK_EVENT_INVALID_FIELD_PREFIX + "+".join(fields)
    return RiskEventDropReason.INVALID_EVENT.value


class RiskEventProcessCounter:
    """一批事件共用一个计数器，按（策略, 结果, 原因）聚合后在 flush 时上报一次。"""

    def __init__(self) -> None:
        self._counter: Counter = Counter()

    def record(self, event: dict, result: str, reason: str = "") -> None:
        """记一条处理结果；计数不能影响建单，所以这里只做字典操作。"""

        strategy_id = event.get("strategy_id") if isinstance(event, dict) else None
        key = (str(strategy_id) if strategy_id is not None else RISK_EVENT_UNKNOWN_STRATEGY, result, reason)
        self._counter[key] += 1

    def flush(self) -> None:
        if not self._counter:
            return
        records = [
            {
                "metrics": {"risk_event_process_count": count},
                "dimension": {"strategy_id": strategy_id, "result": result, "reason": reason},
            }
            for (strategy_id, result, reason), count in self._counter.items()
        ]
        self._counter.clear()
        RiskEventProcessMetric(records=records).async_report()
