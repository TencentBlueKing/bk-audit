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
from django.http import Http404
from django.test import override_settings

from services.web.risk.constants import RiskDisplayStatus, RiskStatus
from services.web.risk.models import Risk, TicketNode
from services.web.risk.tasks import report_risk_stage_duration
from tests.base import TestCase
from tests.test_risk.test_tickets.constants import RISK_INFO


class StageFixture(TestCase):
    start = datetime(2025, 1, 1, tzinfo=timezone.utc)

    def setUp(self):
        self.enterContext(patch.object(Risk, "iam_risk_filter", return_value=Q(strategy_id=1)))

    def at(self, seconds):
        return self.start + timedelta(seconds=seconds)

    def add_risk(self, *events, is_test=False, **fields):
        risk = Risk.objects.create(**{**RISK_INFO, "event_time": self.start, **fields})
        for action, seconds in events:
            self.add_node(risk, action, seconds, is_test=is_test)
        return risk

    def add_node(self, risk, action, seconds, **fields):
        return TicketNode.objects.create(
            risk_id=risk.pk, operator="admin", action=action, timestamp=self.at(seconds).timestamp(), **fields
        )


class TestRiskStageDuration(StageFixture):
    def setUp(self):
        super().setUp()
        self.risk = self.add_risk()

    def timeline(self, **kwargs):
        return resource.risk.get_risk_stage_duration.request(risk_id=self.risk.risk_id, **kwargs)

    def test_direct_execution_and_close(self):
        self.add_node(self.risk, "CloseRisk", 410)
        self.add_node(self.risk, "NewRisk", 10)
        self.add_node(self.risk, "AutoProcess", 30)
        Risk.objects.filter(pk=self.risk.pk).update(
            last_operate_time=self.start + timedelta(days=1), display_status=RiskDisplayStatus.FOR_APPROVE
        )

        result = self.timeline()
        self.assertEqual(result["creation_delay_seconds"], 10)
        self.assertEqual(result["created_at"], self.at(10))
        self.assertEqual(result["closed_at"], self.at(410))
        self.assertEqual(result["total_seconds"], 400)
        self.assertEqual(
            [(stage["stage"], stage["duration_seconds"]) for stage in result["stages"]],
            [(RiskStatus.NEW, 20), (RiskStatus.AUTO_PROCESS, 380)],
        )

    def test_observation_cutoff_includes_boundary_and_preserves_precision(self):
        self.add_node(self.risk, "NewRisk", 10.125)
        self.add_node(self.risk, "ForApprove", 30.5)
        self.add_node(self.risk, "AutoProcess", 60)
        self.add_node(self.risk, "CloseRisk", 70)

        result = self.timeline(as_of="2025-01-01T08:00:30.500+08:00")
        self.assertEqual(result["as_of"], self.at(30.5))
        self.assertEqual(result["creation_delay_seconds"], 10.125)
        self.assertEqual(result["stages"][0]["duration_seconds"], 20.375)
        self.assertEqual(result["stages"][1]["elapsed_seconds"], 0)
        self.assertIsNone(result["stages"][1]["duration_seconds"])
        self.assertIsNone(result["closed_at"])
        self.assertEqual(self.timeline(as_of=self.at(40))["stages"][1]["elapsed_seconds"], 9.5)

    def test_clock_skew_and_reversed_close_are_excluded(self):
        self.add_node(self.risk, "CloseRisk", 1)
        self.add_node(self.risk, "NewRisk", 2)
        Risk.objects.filter(pk=self.risk.pk).update(event_time=self.start + timedelta(seconds=5))
        result = self.timeline()
        self.assertIsNone(result["creation_delay_seconds"])
        self.assertEqual(result["creation_delay_reason"], "clock_skew")
        self.assertIsNone(result["total_seconds"])
        self.assertEqual(result["total_reason"], "reversed")

    def test_visibility_and_test_data_isolation(self):
        self.add_node(self.risk, "AutoProcess", 10)
        self.add_node(self.risk, "NewRisk", 20, is_test=True)
        self.add_risk(("AutoProcess", 10), strategy_id=2)
        self.assertEqual(self.timeline(is_test=True)["stages"][0]["stage"], RiskStatus.NEW)
        result = resource.risk.get_risk_stage_duration.request()
        self.assertEqual(len(result["strategies"]), 1)
        self.assertEqual(result["strategies"][0]["missing_creation_count"], 1)
        self.assertEqual(self.timeline()["stages"][0]["stage"], RiskStatus.AUTO_PROCESS)
        with patch.object(Risk, "iam_risk_filter", return_value=Q(pk__in=[])), self.assertRaises(Http404):
            self.timeline()

    def test_unknown_approval_exit_is_completed(self):
        self.add_node(self.risk, "NewRisk", 10)
        self.add_node(self.risk, "ForApprove", 20)
        self.add_node(self.risk, "AutoProcess", 40)
        row = self.timeline(stage="for_approve")["stages"][0]
        self.assertFalse(row["in_progress"])
        self.assertIsNone(row["exited_at"])
        self.assertEqual(row["reason"], "missing_transition")

    def test_active_stage_retains_risk_id_and_elapsed_seconds(self):
        self.add_node(self.risk, "NewRisk", 0)
        self.add_node(self.risk, "AutoProcess", 20)
        result = self.timeline(as_of=self.at(40), stage=RiskStatus.AUTO_PROCESS)
        self.assertEqual(result["risk_id"], self.risk.pk)
        self.assertEqual(result["stages"][0]["elapsed_seconds"], 20)
        self.assertTrue(result["stages"][0]["in_progress"])


class TestRiskStageFunnel(StageFixture):
    def funnel(self, **params):
        params.setdefault("as_of", self.at(100))
        return resource.risk.get_risk_stage_duration.request(**params)["strategies"][0]

    def test_historical_approvals_count_as_missing_samples(self):
        snapshot = {"status": {"current_status": "FINISHED", "approve_result": True}}
        for _ in range(10):
            risk = self.add_risk(("NewRisk", 10), ("AutoProcess", 60))
            node = self.add_node(risk, "ForApprove", 20, status="finished", process_result=snapshot)
        TicketNode.objects.filter(pk=node.pk).update(
            external_started_at=self.at(25), external_finished_at=self.at(40), local_finished_at=self.at(50)
        )
        approval = self.funnel(stage="for_approve")["stages"][0]
        self.assertEqual(approval["results"], {"approved": 10})
        for key in ("sync_delay_seconds", "external_duration_seconds"):
            stats = approval[key]
            self.assertEqual((stats["valid_count"], stats["missing_count"], stats["coverage"]), (1, 9, 0.1))
        self.assertEqual(approval["sync_delay_seconds"]["p50"], 10)
        self.assertEqual(approval["sync_delay_seconds"]["missing_reasons"], {"missing": 9})
        before = self.funnel(stage="for_approve", as_of=self.at(35))["stages"][0]
        self.assertEqual(before["results"], {"approved": 9, "unknown": 1})

    def test_repeated_close_counts_first_only(self):
        risk = self.add_risk(("NewRisk", 10), ("CloseRisk", 30), ("CloseRisk", 50))
        result = resource.risk.get_risk_stage_duration.request(risk_id=risk.pk)
        self.assertEqual(result["total_seconds"], 20)
        self.assertEqual(result["closed_at"], self.at(30))
        self.assertEqual(len(result["rounds"]), 1)
        totals = self.funnel()["total_seconds"]
        self.assertEqual((totals["valid_count"], totals["p50"]), (1, 20))

    def test_cohort_paths_and_repeated_stages(self):
        risk = self.add_risk(
            ("NewRisk", 0),
            ("ForApprove", 1),
            ("ForApprove", 2),
            ("AutoProcess", 3),
            ("CloseRisk", 4),
            ("ReOpen", 20),
            ("AutoProcess", 21),
            ("CloseRisk", 30),
        )
        self.add_risk(("NewRisk", 0), ("AutoProcess", 2), ("CloseRisk", 8))
        self.add_risk(("NewRisk", 0), ("CloseRisk", 0))
        self.add_risk(("NewRisk", 1), ("CloseRisk", 2))
        self.add_risk(("AutoProcess", 0))
        self.add_risk(("NewRisk", 0), strategy_id=2)
        result = self.funnel(strategy_id=1, created_from=self.start, created_to=self.start + timedelta(seconds=1))
        self.assertEqual(result["created_count"], 3)
        self.assertEqual(result["missing_creation_count"], 1)
        self.assertEqual(result["total_seconds"]["valid_count"], 4)
        self.assertEqual(result["total_seconds"]["p50"], 4)
        self.assertEqual(result["total_seconds"]["p95"], 10)
        stages = {stage["stage"]: stage for stage in result["stages"]}
        self.assertEqual(stages[RiskStatus.NEW]["transitions"], {"for_approve": 1, "auto_process": 1, "closed": 1})
        approval = stages[RiskStatus.FOR_APPROVE]
        self.assertEqual((approval["risk_count"], approval["stage_count"], approval["arrival_rate"]), (1, 2, 1 / 3))
        self.assertEqual(approval["transitions"], {RiskStatus.FOR_APPROVE: 1, "dispatch_pending": 1})
        self.assertEqual(stages[RiskStatus.AUTO_PROCESS]["stage_count"], 3)
        self.assertEqual(stages[RiskStatus.AUTO_PROCESS]["risk_count"], 2)
        detail = resource.risk.get_risk_stage_duration.request(risk_id=risk.pk)
        self.assertEqual(detail["total_seconds"], 14)
        self.assertEqual(stages[RiskStatus.NEW]["duration_seconds"]["p50"], 1)

    def test_empty_completed_samples_and_test_isolation(self):
        self.add_risk(("NewRisk", 0), ("CloseRisk", 10), ("ReOpen", 20))
        self.add_risk(("NewRisk", 0), ("CloseRisk", 30), is_test=True)
        totals = self.funnel()["total_seconds"]
        self.assertEqual((totals["valid_count"], totals["p50"]), (1, 10))
        self.assertEqual(self.funnel(is_test=True)["total_seconds"]["p50"], 30)
        with patch.object(Risk, "iam_risk_filter", return_value=Q(pk__in=[])):
            self.assertEqual(resource.risk.get_risk_stage_duration.request()["strategies"], [])


@override_settings(LOG_EXPORT_STATUS_DATA_ID=1, LOG_EXPORT_STATUS_ACCESS_TOKEN="test")
class TestRiskStageMonitor(StageFixture):
    def setUp(self):
        super().setUp()
        self.receiver = self.enterContext(
            patch("core.monitor.api.bk_monitor.report_metric", return_value={"results": [{}]})
        )

    def report(self, seconds):
        end = self.at(seconds)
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

    def test_unknown_approval_exit_is_missing_once(self):
        self.add_risk(("NewRisk", 10), ("ForApprove", 20), ("AutoProcess", 40))
        key = ("1", RiskStatus.FOR_APPROVE, "duration", "")
        metrics = self.report(600)[key]
        self.assertEqual(metrics["risk_stage_in_progress_count"], 0)
        self.assertEqual(metrics["risk_stage_missing_count"], 1)
        self.assertNotIn(key, self.report(1200))

    def test_completion_window_and_snapshot(self):
        self.add_risk(("NewRisk", 1), ("AutoProcess", 10), ("CloseRisk", 600))
        self.add_risk(("NewRisk", 1), ("AutoProcess", 20), ("CloseRisk", 1200), status=RiskStatus.CLOSED)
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

    def test_sync_delay_by_source(self):
        delays = {"poll": 300, "callback": 2, "compensation_poll": 10}
        for source, delay in delays.items():
            risk = self.add_risk(("NewRisk", 10), ("CloseRisk", 410))
            self.add_node(
                risk,
                "AutoProcess",
                30,
                sync_source=source,
                terminal_reason="terminal",
                external_started_at=self.at(40),
                external_finished_at=self.at(100),
                local_finished_at=self.at(100 + delay),
            )
        records = self.report(600)
        for source, delay in delays.items():
            metrics = records[("1", RiskStatus.AUTO_PROCESS, "sync_delay", source)]
            self.assertEqual(metrics["risk_stage_p50_seconds"], delay)
            self.assertEqual(metrics["risk_stage_valid_count"], 1)

    def test_funnel_reconciliation_and_sources(self):
        for index in range(1, 21):
            risk = self.add_risk(("NewRisk", 0), ("AutoProcess", 599), ("CloseRisk", 599 + index))
            TicketNode.objects.filter(risk_id=risk.pk, action="AutoProcess").update(
                external_started_at=self.at(599),
                external_finished_at=self.at(600),
                local_finished_at=self.at(600 if index == 1 else 601),
                terminal_reason="terminal",
                sync_source={1: "callback", 2: "creation", 3: "compensation_poll"}.get(index, "poll"),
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
        self.assertEqual(records[(*execution, "sync_delay", "poll")]["risk_stage_valid_count"], 17)
        for source in ("creation", "compensation_poll"):
            self.assertEqual(records[(*execution, "sync_delay", source)]["risk_stage_valid_count"], 1)
        self.assertEqual(records[(*execution, "external_duration", "")]["risk_stage_valid_count"], 20)
        self.assertEqual(records[("2", RiskStatus.AUTO_PROCESS, "duration", "")]["risk_stage_valid_count"], 1)

        with patch.object(Risk, "iam_risk_filter", return_value=Q(strategy_id=1)):
            result = resource.risk.get_risk_stage_duration.request(
                created_from=self.start,
                created_to=self.at(600),
                as_of=self.at(1200),
            )
        stage = next(row for row in result["strategies"][0]["stages"] if row["stage"] == RiskStatus.AUTO_PROCESS)
        self.assertEqual(stage["duration_seconds"]["valid_count"], stats["risk_stage_valid_count"])
        self.assertEqual(stage["duration_seconds"]["p95"], stats["risk_stage_p95_seconds"])
        self.assertEqual(stage["duration_seconds"]["coverage"], stats["risk_stage_coverage"])

    @patch("services.web.risk.stage_monitor.BKMONITOR_METRIC_MAX_BATCH_SIZE", 1)
    def test_retry_skips_acknowledged_chunks(self):
        self.add_risk(("NewRisk", 10))
        self.receiver.side_effect = [{"results": [{}]}, RuntimeError("unavailable"), {"results": [{}]}]
        end = self.at(600)
        self.addCleanup(cache.delete, f"risk:stage:reported:{int(end.timestamp())}")
        with patch("services.web.risk.tasks.timezone.now", return_value=end):
            report_risk_stage_duration()
            report_risk_stage_duration()
        self.assertEqual(self.receiver.call_count, 3)
        self.assertEqual(self.receiver.call_args_list[1], self.receiver.call_args_list[2])
        self.assertNotEqual(self.receiver.call_args_list[0], self.receiver.call_args_list[1])
