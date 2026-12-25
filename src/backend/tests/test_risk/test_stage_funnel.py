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
from django.db.models import Q

from services.web.risk.constants import RiskStatus
from services.web.risk.models import Risk, TicketNode
from tests.base import TestCase
from tests.test_risk.test_tickets.constants import RISK_INFO


class TestRiskStageFunnel(TestCase):
    start = datetime(2025, 1, 1, tzinfo=timezone.utc)

    def setUp(self):
        iam = patch.object(Risk, "iam_risk_filter", return_value=Q(strategy_id=1))
        iam.start()
        self.addCleanup(iam.stop)

    def add_risk(self, *events, **fields):
        risk = Risk.objects.create(**{**RISK_INFO, "event_time": self.start, **fields})
        for action, seconds in events:
            TicketNode.objects.create(
                risk_id=risk.risk_id, operator="admin", action=action, timestamp=self.start.timestamp() + seconds
            )
        return risk

    def funnel(self, **params):
        return resource.risk.get_risk_stage_duration.request(as_of=self.start + timedelta(seconds=100), **params)[
            "strategies"
        ][0]

    def test_nearest_rank_counts_only_completed_intervals(self):
        for seconds in range(1, 21):
            self.add_risk(("NewRisk", 0), ("AutoProcess", 1), ("CloseRisk", seconds + 1))
        self.add_risk(("NewRisk", 0), ("AutoProcess", 1), ("CloseRisk", 101))
        self.add_risk(("NewRisk", 0), ("AutoProcess", 1), ("AutoProcess", 1), ("CloseRisk", 2))

        result = self.funnel()
        execution = next(stage for stage in result["stages"] if stage["stage"] == RiskStatus.AUTO_PROCESS)
        self.assertEqual(execution["in_progress_count"], 1)
        self.assertEqual(
            execution["duration_seconds"],
            {
                "applicable_count": 22,
                "valid_count": 20,
                "missing_count": 2,
                "missing_reasons": {"ambiguous": 2},
                "coverage": 20 / 22,
                "p50": 10,
                "p90": 18,
                "p95": 19,
            },
        )
        self.assertEqual(result["creation_delay_seconds"]["p50"], 0)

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
        self.assertEqual(result["total_seconds"]["valid_count"], 3)
        self.assertEqual(result["total_seconds"]["p50"], 8)
        self.assertEqual(result["total_seconds"]["p95"], 14)
        stages = {stage["stage"]: stage for stage in result["stages"]}
        self.assertEqual(
            stages[RiskStatus.NEW]["transitions"],
            {
                RiskStatus.FOR_APPROVE: 1,
                RiskStatus.AUTO_PROCESS: 1,
                RiskStatus.CLOSED: 1,
            },
        )
        approval = stages[RiskStatus.FOR_APPROVE]
        self.assertEqual((approval["risk_count"], approval["stage_count"], approval["arrival_rate"]), (1, 2, 1 / 3))
        self.assertEqual(approval["transitions"], {RiskStatus.FOR_APPROVE: 1, "dispatch_pending": 1})
        self.assertEqual(stages[RiskStatus.AUTO_PROCESS]["stage_count"], 3)
        self.assertEqual(stages[RiskStatus.AUTO_PROCESS]["risk_count"], 2)
        detail = resource.risk.get_risk_stage_duration.request(risk_id=risk.pk)
        self.assertEqual(detail["total_seconds"], 14)
        self.assertEqual(stages[RiskStatus.NEW]["duration_seconds"]["p50"], 1)

    def test_empty_completed_samples_and_test_isolation(self):
        risk = self.add_risk(("NewRisk", 0))
        TicketNode.objects.create(
            risk_id=risk.pk, action="NewRisk", operator="admin", timestamp=self.start.timestamp(), is_test=True
        )
        TicketNode.objects.create(
            risk_id=risk.pk, action="CloseRisk", operator="admin", timestamp=self.start.timestamp() + 10, is_test=True
        )
        self.assertIsNone(self.funnel()["total_seconds"]["p50"])
        self.assertEqual(self.funnel(is_test=True)["total_seconds"]["p50"], 10)
        with patch.object(Risk, "iam_risk_filter", return_value=Q(pk__in=[])):
            self.assertEqual(resource.risk.get_risk_stage_duration.request()["strategies"], [])
