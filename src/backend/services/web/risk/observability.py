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
