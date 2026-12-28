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

import datetime

from django.test import TestCase

from services.web.risk.handlers.risk import RiskHandler
from services.web.risk.models import Risk
from services.web.scene.constants import ResourceVisibilityType
from services.web.scene.models import ResourceBinding, ResourceBindingScene, Scene
from services.web.strategy_v2.constants import StrategyStatusChoices
from services.web.strategy_v2.models import Strategy


class TestCreateRiskWithStrategyStatus(TestCase):
    def setUp(self):
        # Common timestamps
        self.now_ms = int(datetime.datetime.now().timestamp() * 1000)

    def test_skip_when_strategy_disabled(self):
        # Prepare a disabled strategy
        Strategy.objects.create(strategy_id=101, status=StrategyStatusChoices.DISABLED.value)

        event = {
            "strategy_id": 101,
            "raw_event_id": "raw-001",
            "event_time": self.now_ms,
            "event_data": {},
            "event_evidence": "[]",
        }

        eligible = RiskHandler.fetch_eligible_strategy_ids()
        created, risk = RiskHandler().create_risk(event, eligible)

        self.assertFalse(created)
        self.assertIsNone(risk)
        self.assertEqual(Risk.objects.count(), 0)

    def test_create_when_strategy_running(self):
        # Prepare a running strategy with a bound scene (required for risk creation)
        strategy = Strategy.objects.create(strategy_id=102, status=StrategyStatusChoices.RUNNING.value)
        scene = Scene.objects.create(name="Test Scene")
        ResourceBindingScene.objects.create(
            binding=ResourceBinding.objects.create(
                resource_type=ResourceVisibilityType.STRATEGY,
                resource_id=str(strategy.strategy_id),
            ),
            scene=scene,
        )

        event = {
            "strategy_id": 102,
            "raw_event_id": "raw-002",
            "event_time": self.now_ms,
            "event_data": {},
            "event_evidence": "[]",
        }

        eligible = RiskHandler.fetch_eligible_strategy_ids()
        created, risk = RiskHandler().create_risk(event, eligible)

        self.assertTrue(created)
        self.assertIsNotNone(risk)
        self.assertEqual(Risk.objects.filter(strategy_id=102, raw_event_id="raw-002").count(), 1)
        self.assertFalse(
            ResourceBinding.objects.filter(
                resource_type=ResourceVisibilityType.RISK,
                resource_id=risk.risk_id,
            ).exists()
        )

    def test_existing_risk_not_updated_when_disabled(self):
        # Strategy disabled
        strategy = Strategy.objects.create(strategy_id=103, status=StrategyStatusChoices.DISABLED.value)

        # Create an existing risk for the same strategy/raw_event_id
        existing = Risk.objects.create(
            strategy=strategy,
            raw_event_id="raw-003",
            event_time=datetime.datetime.fromtimestamp(self.now_ms / 1000),
            event_end_time=datetime.datetime.fromtimestamp(self.now_ms / 1000),
            event_data={},
            event_type=[],
        )

        later_ms = self.now_ms + 60_000
        event = {
            "strategy_id": 103,
            "raw_event_id": "raw-003",
            "event_time": later_ms,
            "event_data": {},
            "event_evidence": "[]",
        }

        eligible = RiskHandler.fetch_eligible_strategy_ids()
        created, risk = RiskHandler().create_risk(event, eligible)

        # Should skip and not touch the existing risk
        self.assertFalse(created)
        self.assertIsNone(risk)

        existing.refresh_from_db()
        self.assertEqual(int(existing.event_end_time.timestamp()), int(self.now_ms / 1000))

    def test_existing_risk_event_data_updated_when_event_time_is_later(self):
        strategy = Strategy.objects.create(strategy_id=104, status=StrategyStatusChoices.RUNNING.value)
        existing = Risk.objects.create(
            strategy=strategy,
            raw_event_id="raw-004",
            event_time=datetime.datetime.fromtimestamp(self.now_ms / 1000),
            event_end_time=datetime.datetime.fromtimestamp(self.now_ms / 1000),
            event_data={"result": "old"},
            event_type=[],
        )

        later_ms = self.now_ms + 60_000
        event = {
            "strategy_id": 104,
            "raw_event_id": "raw-004",
            "event_time": later_ms,
            "event_data": {"result": "new"},
            "event_evidence": "[]",
        }

        eligible = RiskHandler.fetch_eligible_strategy_ids()
        created, risk = RiskHandler().create_risk(event, eligible)

        self.assertFalse(created)
        self.assertEqual(risk.risk_id, existing.risk_id)

        existing.refresh_from_db()
        self.assertEqual(int(existing.event_end_time.timestamp()), int(later_ms / 1000))
        self.assertEqual(existing.event_data, {"result": "new"})

    def test_open_risk_without_end_accepts_later_event(self):
        strategy = Strategy.objects.create(strategy_id=105, status=StrategyStatusChoices.RUNNING.value)
        existing = Risk.objects.create(
            strategy=strategy,
            raw_event_id="raw-005",
            event_time=datetime.datetime.fromtimestamp(self.now_ms / 1000),
            event_end_time=None,
            event_type=[],
        )
        event = {
            "strategy_id": strategy.pk,
            "raw_event_id": existing.raw_event_id,
            "event_time": self.now_ms + 60000,
            "event_data": {"result": "new"},
            "event_evidence": "[]",
        }
        eligible = RiskHandler.fetch_eligible_strategy_ids()
        handler = RiskHandler()
        handler.create_risk(dict(event, event_time=self.now_ms - 60000), eligible)
        existing.refresh_from_db()
        self.assertIsNone(existing.event_end_time)
        self.assertIsNone(existing.event_data)

        created, risk = handler.create_risk(event, eligible)
        self.assertFalse(created)
        self.assertEqual(risk.pk, existing.pk)
        existing.refresh_from_db()
        self.assertEqual(round(existing.event_end_time.timestamp() * 1000), event["event_time"])
        self.assertEqual(existing.event_data, event["event_data"])
