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
from bk_resource.exceptions import ValidateException
from django.db.models import Q
from django.http import Http404

from services.web.risk.constants import RiskDisplayStatus, RiskStatus
from services.web.risk.models import Risk, TicketNode
from tests.base import TestCase
from tests.test_risk.test_tickets.constants import RISK_INFO


class TestRiskStageDuration(TestCase):
    start = datetime(2025, 1, 1, tzinfo=timezone.utc)

    def setUp(self):
        iam = patch.object(Risk, "iam_risk_filter", return_value=~Q(pk=None))
        iam.start()
        self.addCleanup(iam.stop)
        self.risk = Risk.objects.create(**{**RISK_INFO, "event_time": self.start})

    def add_node(self, action, seconds, **fields):
        return TicketNode.objects.create(
            risk_id=self.risk.risk_id,
            operator="admin",
            action=action,
            timestamp=self.start.timestamp() + seconds,
            **fields,
        )

    def timeline(self, **kwargs):
        return resource.risk.get_risk_stage_duration.request(risk_id=self.risk.risk_id, **kwargs)

    def test_direct_execution_and_close(self):
        close = self.add_node("CloseRisk", 410)
        created = self.add_node("NewRisk", 10)
        execution = self.add_node("AutoProcess", 30)
        Risk.objects.filter(pk=self.risk.pk).update(
            last_operate_time=self.start + timedelta(days=1), display_status=RiskDisplayStatus.FOR_APPROVE
        )

        result = self.timeline()
        self.assertEqual([e["node_id"] for e in result["events"]], [created.id, execution.id, close.id])
        self.assertEqual(result["creation_delay_seconds"], 10)
        self.assertEqual(result["created_at"], self.start + timedelta(seconds=10))
        self.assertEqual(result["closed_at"], self.start + timedelta(seconds=410))
        self.assertEqual(result["close_gap_seconds"], 0)
        self.assertEqual(result["total_seconds"], 400)
        self.assertEqual(
            [(stage["stage"], stage["duration_seconds"]) for stage in result["stages"]],
            [(RiskStatus.NEW, 20), (RiskStatus.AUTO_PROCESS, 380)],
        )

    def test_observation_cutoff_includes_boundary_and_preserves_precision(self):
        self.add_node("NewRisk", 10.125)
        self.add_node("ForApprove", 30.5)
        self.add_node("AutoProcess", 60)
        self.add_node("CloseRisk", 70)

        result = self.timeline(as_of="2025-01-01T08:00:30.500+08:00")
        self.assertEqual(result["as_of"], self.start + timedelta(seconds=30.5))
        self.assertEqual(result["creation_delay_seconds"], 10.125)
        self.assertEqual(result["stages"][0]["duration_seconds"], 20.375)
        self.assertEqual(result["stages"][1]["elapsed_seconds"], 0)
        self.assertIsNone(result["stages"][1]["duration_seconds"])
        self.assertIsNone(result["closed_at"])
        self.assertEqual(len(result["events"]), 2)
        self.assertEqual(self.timeline(as_of=self.start + timedelta(seconds=40))["stages"][1]["elapsed_seconds"], 9.5)

    def test_missing_creation_keeps_history_without_fabricating_total(self):
        self.add_node("AutoProcess", 30)
        self.add_node("CloseRisk", 60)
        result = self.timeline()
        self.assertEqual(result["stages"][0]["duration_seconds"], 30)
        self.assertIsNone(result["creation_delay_seconds"])
        self.assertEqual(result["creation_delay_reason"], "missing_creation")
        self.assertIsNone(result["total_seconds"])
        self.assertEqual(result["total_reason"], "missing_creation")

    def test_clock_skew_and_reversed_close_are_excluded(self):
        self.add_node("CloseRisk", 1)
        self.add_node("NewRisk", 2)
        Risk.objects.filter(pk=self.risk.pk).update(event_time=self.start + timedelta(seconds=5))
        result = self.timeline()
        self.assertIsNone(result["creation_delay_seconds"])
        self.assertEqual(result["creation_delay_reason"], "clock_skew")
        self.assertIsNone(result["total_seconds"])
        self.assertEqual(result["total_reason"], "reversed")

    def test_same_timestamp_uses_business_order_and_keeps_zero(self):
        self.add_node("CloseRisk", 0, id="a")
        self.add_node("NewRisk", 0, id="z")
        result = self.timeline()
        self.assertEqual([event["node_id"] for event in result["events"]], ["z", "a"])
        self.assertFalse(any(event["ambiguous"] for event in result["events"]))
        self.assertEqual(result["stages"][0]["duration_seconds"], 0)
        self.assertEqual(result["creation_delay_seconds"], 0)
        self.assertEqual(result["total_seconds"], 0)
        self.assertEqual(result["close_gap_seconds"], 0)

    def test_ambiguous_stage_order_excludes_only_affected_durations(self):
        self.add_node("NewRisk", 10)
        self.add_node("ForApprove", 30, id="z")
        self.add_node("AutoProcess", 30, id="a")
        self.add_node("CloseRisk", 40)
        result = self.timeline()
        self.assertEqual(
            [(event["node_id"], event["ambiguous"]) for event in result["events"][1:3]], [("a", True), ("z", True)]
        )
        self.assertEqual(result["stages"][0]["duration_seconds"], 20)
        for stage in result["stages"][1:]:
            self.assertIsNone(stage["duration_seconds"])
            self.assertEqual(stage["reason"], "ambiguous")
        self.assertEqual(result["total_seconds"], 30)
        self.assertIsNone(self.timeline(as_of=self.start + timedelta(seconds=35))["stages"][-1]["elapsed_seconds"])

    def test_visibility_and_test_data_isolation(self):
        self.add_node("NewRisk", 10)
        self.add_node("AutoProcess", 20, is_test=True)
        self.assertEqual([event["action"] for event in self.timeline()["events"]], ["NewRisk"])
        self.assertEqual([event["action"] for event in self.timeline(is_test=True)["events"]], ["AutoProcess"])
        with patch.object(Risk, "iam_risk_filter", return_value=Q(pk__in=[])):
            with self.assertRaises(Http404):
                self.timeline()
            with self.assertRaises(Http404):
                self.timeline(is_test=True)

    def test_invalid_request(self):
        with self.assertRaises(ValidateException):
            resource.risk.get_risk_stage_duration.request(is_test=True)
        with self.assertRaises(ValidateException):
            self.timeline(as_of="invalid")
        with self.assertRaises(ValidateException):
            self.timeline(is_test="invalid")

    def test_close_without_known_prior_stage_has_no_gap_sample(self):
        self.add_node("CloseRisk", 10)
        result = self.timeline()
        self.assertEqual(result["closed_at"], self.start + timedelta(seconds=10))
        self.assertIsNone(result["close_gap_seconds"])
        self.assertEqual(result["close_gap_reason"], "missing_stage")
