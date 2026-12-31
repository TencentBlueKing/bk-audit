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

风险事件建单处理量的指标入口。

``RiskHandler`` 在处理事件的各个出口把「策略、处理结果、失败原因」记入
``RiskEventProcessCounter``，一批事件处理完后聚合上报一次 BKM 自定义指标；
阈值与告警策略由监控平台配置，不在代码里定义。
"""

from collections import Counter

from rest_framework.settings import api_settings

from core.monitor import Metric, MetricDimension, MetricField
from services.web.risk.constants import (
    RISK_EVENT_INVALID_FIELD_PREFIX,
    RISK_EVENT_UNKNOWN_STRATEGY,
    RiskEventDropReason,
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
