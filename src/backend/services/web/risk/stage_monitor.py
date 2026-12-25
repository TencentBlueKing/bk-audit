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


from collections import defaultdict
from datetime import timedelta

from django.core.cache import cache
from django.db.models import Exists, OuterRef, Q

from api.bk_monitor.constants import BKMONITOR_METRIC_MAX_BATCH_SIZE
from core.lock import CacheLock
from core.monitor import Metric, MetricDimension, MetricField
from services.web.risk.constants import RiskStatus, SyncSource
from services.web.risk.handlers.ticket import CloseRisk
from services.web.risk.models import Risk, TicketNode
from services.web.risk.stage_query import iter_timelines
from services.web.risk.stage_statistics import duration_statistics, external_samples


def _timelines(start, end):
    # 已关单只需回看窗口内有流转的单据，入选后仍读取完整历史。
    nodes = TicketNode.objects.filter(is_test=False, timestamp__lt=end.timestamp())
    recent = nodes.filter(risk_id=OuterRef("pk")).filter(
        Q(timestamp__gte=start.timestamp()) | Q(status_transitions__timestamp__gte=start.timestamp())
    )
    later_close = TicketNode.objects.filter(
        risk_id=OuterRef("pk"), is_test=False, action=CloseRisk.__name__, timestamp__gte=end.timestamp()
    )
    risks = Risk.objects.filter(~Q(status=RiskStatus.CLOSED) | Exists(recent) | Exists(later_close))
    return iter_timelines(risks, nodes, end - timedelta(microseconds=1))


class RiskStageMetric(Metric):
    documentation = "风险阶段完成窗口耗时与在途快照"
    metric_fields = {
        "risk_stage_applicable_count": MetricField("适用样本数", "count"),
        "risk_stage_valid_count": MetricField("有效样本数", "count"),
        "risk_stage_missing_count": MetricField("缺失样本数", "count"),
        "risk_stage_coverage": MetricField("有效样本占比（0 至 1）", "ratio"),
        "risk_stage_in_progress_count": MetricField("窗口结束前仍在途的阶段次数", "count"),
        "risk_stage_max_elapsed_seconds": MetricField("在途阶段最长有效停留", "s"),
        **{f"risk_stage_p{rank}_seconds": MetricField(f"最近秩 P{rank}", "s") for rank in (50, 90, 95)},
    }
    dimension_fields = {
        "strategy_id": MetricDimension("策略 ID，整轮统计为空"),
        "stage": MetricDimension("风险阶段，整轮统计为空"),
        "metric": MetricDimension("阶段停留、外部耗时或整轮统计"),
        "sync_source": MetricDimension("仅同步延迟按来源分组"),
    }


def _records(start, end):
    samples = defaultdict(list)
    active = defaultdict(list)
    completed = 0
    for timeline in _timelines(start, end):
        if not timeline["created_at"]:
            continue
        for stage in timeline["stages"]:
            group = (timeline["strategy_id"], stage["stage"])
            key = (*group, "duration", "")
            if stage["in_progress"]:
                samples.setdefault(key, [])
                elapsed = (end - stage["entered_at"]).total_seconds() if stage["elapsed_seconds"] is not None else None
                active[group].append(elapsed)
                continue
            observed_at = stage["exited_at"] or stage["exit_observed_at"]
            if not start <= observed_at < end:
                continue
            completed += 1
            samples[key].append((stage["duration_seconds"], stage["reason"]))
            for metric, sample in external_samples(stage):
                source = ""
                if metric == "sync_delay":
                    source = stage["external"]["sync_source"]
                    if source not in SyncSource.values:
                        source = SyncSource.UNKNOWN
                samples[(*group, metric, source)].append(sample)

    timestamp = int(end.timestamp() * 1000)
    yield {
        "timestamp": timestamp,
        "dimension": {"strategy_id": "", "stage": "", "metric": "window", "sync_source": ""},
        "metrics": {"risk_stage_applicable_count": completed},
    }
    for (strategy_id, name, metric, source), values in samples.items():
        stats = duration_statistics(values)
        metrics = {}
        for key in ("applicable_count", "valid_count", "missing_count", "coverage", "p50", "p90", "p95"):
            if stats[key] is not None:
                suffix = "_seconds" if key.startswith("p") else ""
                metrics[f"risk_stage_{key}{suffix}"] = stats[key]
        if metric == "duration":
            current = active[strategy_id, name]
            metrics["risk_stage_in_progress_count"] = len(current)
            elapsed = [seconds for seconds in current if seconds is not None]
            if elapsed:
                metrics["risk_stage_max_elapsed_seconds"] = max(elapsed)
        yield {
            "timestamp": timestamp,
            "dimension": {"strategy_id": strategy_id, "stage": name, "metric": metric, "sync_source": source},
            "metrics": metrics,
        }


def report_stage_window(end):
    key = f"risk:stage:reported:{int(end.timestamp())}"
    with CacheLock(f"{key}:lock") as acquired:
        if not acquired:
            return
        # 每批确认后保存已上报维度，重试时跳过成功批次。
        sent = cache.get(key) or set()
        if sent is True:
            return
        pending = [
            row for row in _records(end - timedelta(minutes=10), end) if tuple(row["dimension"].values()) not in sent
        ]
        size = BKMONITOR_METRIC_MAX_BATCH_SIZE
        for offset in range(0, len(pending), size):
            batch = pending[offset : offset + size]
            if RiskStageMetric(records=batch).report() is None:
                return
            sent.update(tuple(row["dimension"].values()) for row in batch)
            cache.set(key, sent, timeout=None)
        cache.set(key, True, timeout=None)
