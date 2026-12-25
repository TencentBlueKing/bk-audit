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


from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from bk_resource import resource
from django.core.cache import cache
from django.db.models import Q
from django.test import override_settings

from services.web.risk.constants import RiskStatus
from services.web.risk.models import Risk, TicketNode
from services.web.risk.tasks import report_risk_stage_duration
from tests.base import TestCase
from tests.test_risk.test_tickets.constants import RISK_INFO


@override_settings(LOG_EXPORT_STATUS_DATA_ID=1, LOG_EXPORT_STATUS_ACCESS_TOKEN="test")
class TestRiskStageMonitor(TestCase):
    start = datetime(2025, 1, 1, tzinfo=timezone.utc)

    def setUp(self):
        receiver = patch("core.monitor.api.bk_monitor.report_metric", return_value={"results": [{}]})
        self.receiver = receiver.start()
        self.addCleanup(receiver.stop)

    def add_risk(self, *events, is_test=False, **fields):
        risk = Risk.objects.create(**{**RISK_INFO, "event_time": self.start, **fields})
        for action, seconds in events:
            TicketNode.objects.create(
                risk_id=risk.pk,
                operator="admin",
                action=action,
                timestamp=self.start.timestamp() + seconds,
                is_test=is_test,
            )
        return risk

    def report(self, seconds):
        end = self.start + timedelta(seconds=seconds)
        self.addCleanup(cache.delete, f"risk:stage:reported:{int(end.timestamp())}")
        self.receiver.reset_mock()
        with patch("services.web.risk.tasks.timezone.now", return_value=end):
            report_risk_stage_duration()
            report_risk_stage_duration()
        self.receiver.assert_called_once()
        records = self.receiver.call_args.args[0]["data"]
        for row in records:
            self.assertEqual(row["timestamp"], int(end.timestamp() * 1000))
            self.assertEqual(set(row["dimension"]), {"strategy_id", "stage", "metric", "sync_source", "job"})
        return {
            (
                row["dimension"]["strategy_id"],
                row["dimension"]["stage"],
                row["dimension"]["metric"],
                row["dimension"]["sync_source"],
            ): row["metrics"]
            for row in records
        }

    def test_completion_window_and_snapshot(self):
        self.add_risk(("NewRisk", 1), ("AutoProcess", 10), ("CloseRisk", 600))
        self.add_risk(("NewRisk", 1), ("AutoProcess", 20), ("CloseRisk", 1200))
        self.add_risk(("NewRisk", 1), ("AutoProcess", 20), ("CloseRisk", 700), is_test=True)
        key = ("1", RiskStatus.AUTO_PROCESS, "duration", "")
        first = self.report(600)[key]
        self.assertEqual(first["risk_stage_applicable_count"], 0)
        self.assertEqual(first["risk_stage_in_progress_count"], 2)
        self.assertEqual(first["risk_stage_max_elapsed_seconds"], 590)
        second = self.report(1200)[key]
        self.assertEqual(second["risk_stage_valid_count"], 1)
        self.assertEqual(second["risk_stage_p95_seconds"], 590)
        self.assertEqual(second["risk_stage_in_progress_count"], 1)
        self.assertEqual(self.report(1800)[key]["risk_stage_p50_seconds"], 1180)

    def test_funnel_reconciliation_and_sources(self):
        for index in range(1, 21):
            risk = self.add_risk(("NewRisk", 0), ("AutoProcess", 599), ("CloseRisk", 599 + index))
            TicketNode.objects.filter(risk_id=risk.pk, action="AutoProcess").update(
                external_started_at=self.start + timedelta(seconds=599),
                external_finished_at=self.start + timedelta(seconds=600),
                local_finished_at=self.start + timedelta(seconds=600 if index == 1 else 601),
                terminal_reason="terminal",
                sync_source="callback" if index == 1 else "poll",
            )
        self.add_risk(("NewRisk", 0), ("AutoProcess", 601), ("AutoProcess", 601), ("CloseRisk", 602))
        self.add_risk(("NewRisk", 600), ("AutoProcess", 602), ("CloseRisk", 605), strategy_id=2)
        records = self.report(1200)
        execution = ("1", RiskStatus.AUTO_PROCESS)
        stats = records[(*execution, "duration", "")]
        self.assertEqual(stats["risk_stage_missing_count"], 2)
        self.assertEqual(stats["risk_stage_coverage"], 20 / 22)
        self.assertEqual(stats["risk_stage_p50_seconds"], 10)
        self.assertEqual(stats["risk_stage_p90_seconds"], 18)
        self.assertEqual(stats["risk_stage_p95_seconds"], 19)
        self.assertEqual(records[(*execution, "sync_delay", "callback")]["risk_stage_p50_seconds"], 0)
        self.assertEqual(records[(*execution, "sync_delay", "poll")]["risk_stage_valid_count"], 19)
        self.assertEqual(records[(*execution, "external_duration", "")]["risk_stage_valid_count"], 20)
        self.assertEqual(records[("2", RiskStatus.AUTO_PROCESS, "duration", "")]["risk_stage_valid_count"], 1)

        with patch.object(Risk, "iam_risk_filter", return_value=Q(strategy_id=1)):
            result = resource.risk.get_risk_stage_duration.request(
                created_from=self.start,
                created_to=self.start + timedelta(seconds=600),
                as_of=self.start + timedelta(seconds=1200),
            )
        stage = next(row for row in result["strategies"][0]["stages"] if row["stage"] == RiskStatus.AUTO_PROCESS)
        self.assertEqual(stage["duration_seconds"]["valid_count"], stats["risk_stage_valid_count"])
        self.assertEqual(stage["duration_seconds"]["p95"], stats["risk_stage_p95_seconds"])
        self.assertEqual(stage["duration_seconds"]["coverage"], stats["risk_stage_coverage"])

    def test_empty_window_and_missing_samples(self):
        self.assertEqual(self.report(600)[("", "", "window", "")]["risk_stage_applicable_count"], 0)
        self.add_risk(("NewRisk", 1), ("AutoProcess", 601), ("AutoProcess", 601), ("CloseRisk", 602))
        stats = self.report(1200)[("1", RiskStatus.AUTO_PROCESS, "duration", "")]
        self.assertEqual(stats["risk_stage_valid_count"], 0)
        self.assertEqual(stats["risk_stage_missing_count"], 2)
        self.assertEqual(stats["risk_stage_coverage"], 0)
        self.assertNotIn("risk_stage_p50_seconds", stats)

    def test_failed_delivery_allows_retry(self):
        self.receiver.side_effect = [RuntimeError("monitor unavailable"), {"results": [{}]}]
        end = self.start + timedelta(seconds=1800)
        self.addCleanup(cache.delete, f"risk:stage:reported:{int(end.timestamp())}")
        with patch("services.web.risk.tasks.timezone.now", return_value=end):
            report_risk_stage_duration()
            report_risk_stage_duration()
            report_risk_stage_duration()
        self.assertEqual(self.receiver.call_count, 2)
        self.assertEqual(self.receiver.call_args_list[0], self.receiver.call_args_list[1])
