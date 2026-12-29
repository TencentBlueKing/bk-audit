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

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from math import ceil

from django.utils import timezone

from services.web.risk.models import Risk


@dataclass
class StageInterval:
    stage: str
    started_at: datetime | None
    ended_at: datetime | None

    @property
    def duration_seconds(self) -> float | None:
        if self.started_at and self.ended_at and self.ended_at >= self.started_at:
            return (self.ended_at - self.started_at).total_seconds()
        return None


def detail(risk_id: str) -> list[StageInterval]:
    risk = Risk.objects.get(risk_id=risk_id)
    return [StageInterval("dispatch", risk.event_time, risk.dispatched_at)]


def day_start(day: date) -> datetime:
    return timezone.make_aware(datetime.combine(day, time.min), timezone.get_default_timezone())


def dispatch_candidates(start, stop):
    return Risk.objects.filter(dispatched_at__gte=start, dispatched_at__lt=stop)


def summary(strategy_id: int, start_date: date, end_date: date):
    """统计指定策略下，从事件发生到风险单完成派发用了多久。

    按派发完成日期筛选风险单，包含开始日期和结束日期当天。
    跳过缺少时间或派发早于事件发生的记录，返回有效样本数和耗时的 P50、P90、P95。
    例如，计算 P95 时，将耗时从小到大排序，将样本数乘以 95% 并向上取整，
    再按这个序号取出实际耗时。没有有效样本时，三个分位数都为空。
    """
    start, stop = day_start(start_date), day_start(end_date + timedelta(days=1))
    risks = dispatch_candidates(start, stop)
    return summarize_dispatch(risks, strategy_id)


def summarize_dispatch(risks, strategy_id: int):
    risks = risks.filter(strategy_id=strategy_id)
    samples: list[float] = []
    for risk in risks.only("event_time", "dispatched_at").iterator():
        seconds = StageInterval("dispatch", risk.event_time, risk.dispatched_at).duration_seconds
        if seconds is not None:
            samples.append(seconds)
    samples.sort()
    count = len(samples)
    return [
        {
            "stage": "dispatch",
            "count": count,
            **{f"p{p}": samples[ceil(count * p / 100) - 1] if count else None for p in (50, 90, 95)},
        }
    ]
