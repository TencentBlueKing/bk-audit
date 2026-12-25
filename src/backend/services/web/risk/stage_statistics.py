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

from collections import Counter, defaultdict
from math import ceil
from typing import Iterable

from services.web.risk.constants import RiskStatus


def duration_statistics(samples: Iterable[tuple[float | None, str | None]]) -> dict:
    """按完成区间逐次统计，最近秩法保留真实零值。"""
    values = []
    reasons = Counter()
    for seconds, reason in samples:
        if seconds is None:
            reasons[reason or "missing"] += 1
        else:
            values.append(seconds)
    values.sort()
    valid = len(values)
    missing = sum(reasons.values())
    applicable = valid + missing
    return {
        "applicable_count": applicable,
        "valid_count": valid,
        "missing_count": missing,
        "missing_reasons": dict(reasons),
        "coverage": valid / applicable if applicable else None,
        **{f"p{rank}": values[ceil(valid * rank / 100) - 1] if valid else None for rank in (50, 90, 95)},
    }


EXTERNAL_METRICS = ("external_duration", "sync_delay", "entry_to_start", "completion_to_exit")


def external_samples(stage):
    external = stage["external"]
    if not external:
        return
    for metric in EXTERNAL_METRICS:
        if not external["terminal_reason"] and external[metric + "_seconds"] is None:
            continue
        if metric == "completion_to_exit" and not stage["exited_at"]:
            continue
        yield metric, (external[metric + "_seconds"], external[metric + "_reason"])


class StageStatistics:
    def __init__(self):
        self.risks = set()
        self.count = 0
        self.results = Counter()
        self.transitions = Counter()
        self.samples = defaultdict(list)

    def add(self, risk_id, stage, target):
        self.risks.add(risk_id)
        self.count += 1
        self.results[(stage["external"] or {}).get("result") or "unknown"] += 1
        if stage["exited_at"] or target:
            self.samples["duration"].append((stage["duration_seconds"], stage["reason"]))
            self.transitions[target] += 1
        if stage["external"]:
            for metric in EXTERNAL_METRICS:
                self.samples.setdefault(metric, [])
            for metric, sample in external_samples(stage):
                self.samples[metric].append(sample)

    def summarize(self, name, created_count):
        completed = len(self.samples["duration"])
        return {
            "stage": name,
            "stage_count": self.count,
            "risk_count": len(self.risks),
            "arrival_rate": len(self.risks) / created_count,
            "completed_count": completed,
            "in_progress_count": self.count - completed,
            "results": dict(self.results),
            "transitions": dict(self.transitions),
            **{metric + "_seconds": duration_statistics(samples) for metric, samples in self.samples.items()},
        }


class StrategyStatistics:
    def __init__(self):
        self.missing_creation_count = 0
        self.creation_delays = []
        self.totals = []
        self.close_gaps = []
        self.stages = defaultdict(StageStatistics)

    def add(self, timeline):
        if timeline["created_at"] is None:
            self.missing_creation_count += 1
            return
        self.creation_delays.append((timeline["creation_delay_seconds"], timeline["creation_delay_reason"]))
        if timeline["closed_at"]:
            self.totals.append((timeline["total_seconds"], timeline["total_reason"]))
        for item in timeline["rounds"]:
            if item["closed_at"]:
                self.close_gaps.append((item["close_gap_seconds"], item["close_gap_reason"]))

        # 先按完整路径确定去向，再应用阶段筛选，避免跨越被过滤的节点。
        selected = {id(stage) for stage in timeline["stages"]}
        stages = timeline["all_stages"]
        for index, stage in enumerate(stages):
            if id(stage) not in selected:
                continue
            following = stages[index + 1] if index + 1 < len(stages) else None
            target = RiskStatus.CLOSED if stage["exited_at"] else None
            if following and following["round"] == stage["round"]:
                target = following["stage"]
            self.stages[stage["stage"]].add(timeline["risk_id"], stage, target)

    def summarize(self, strategy_id):
        created_count = len(self.creation_delays)
        return {
            "strategy_id": strategy_id,
            "created_count": created_count,
            "missing_creation_count": self.missing_creation_count,
            "creation_delay_seconds": duration_statistics(self.creation_delays),
            "total_seconds": duration_statistics(self.totals),
            "close_gap_seconds": duration_statistics(self.close_gaps),
            "stages": [stats.summarize(name, created_count) for name, stats in sorted(self.stages.items())],
        }
