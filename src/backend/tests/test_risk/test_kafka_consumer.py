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
from collections import namedtuple
from types import SimpleNamespace
from unittest.mock import ANY, MagicMock, patch

from django.test import TestCase, override_settings

from services.web.risk.constants import RiskEventProcessResult
from services.web.risk.handlers.risk import RiskHandler
from services.web.risk.management.commands.gen_risk import AuditEventKafkaRecordConsumer
from services.web.risk.models import Risk
from services.web.scene.constants import (
    BindingType,
    ResourceVisibilityType,
    SceneStatus,
)
from services.web.scene.models import ResourceBinding, Scene
from services.web.strategy_v2.constants import StrategyStatusChoices
from services.web.strategy_v2.models import Strategy

MockTopicPartition = namedtuple("MockTopicPartition", ["topic", "partition"])


def make_record(topic, partition, offset, *, key=None, value=None):
    return SimpleNamespace(topic=topic, partition=partition, offset=offset, key=key, value=value)


class TestAuditEventKafkaRecordConsumer(TestCase):
    def _build_consumer(self):
        # Minimal dummy Kafka consumer placeholder; not used by these unit tests
        return object()

    @patch("services.web.risk.management.commands.gen_risk.RiskHandler.fetch_eligible_strategy_ids")
    def test_init_fetches_eligible_ids(self, mock_fetch):
        mock_fetch.return_value = {1, 2, 3}
        consumer = AuditEventKafkaRecordConsumer(
            consumer=self._build_consumer(), timeout_ms=1000, max_records=100, sleep_time=0.1
        )
        self.assertEqual(consumer.eligible_strategy_ids, {1, 2, 3})

    @patch("services.web.risk.management.commands.gen_risk.RiskHandler.generate_risk")
    @patch("services.web.risk.management.commands.gen_risk.RiskHandler.fetch_eligible_strategy_ids")
    def test_process_records_refreshes_and_processes(self, mock_fetch, mock_generate):
        # First call (during __init__) returns set A, second call (refresh) returns set B
        mock_fetch.side_effect = [{10}, {20}]
        consumer = AuditEventKafkaRecordConsumer(
            consumer=self._build_consumer(), timeout_ms=1000, max_records=100, sleep_time=0.1
        )
        # Prepare two fake records
        records = [
            make_record("queue_test", 0, 1, value={"event": 1}),
            make_record("queue_test", 0, 2, value={"event": 2}),
        ]
        consumer.process_records(records)

        # After refresh, eligible ids should be updated to second value
        self.assertEqual(consumer.eligible_strategy_ids, {20})
        # And generate_risk called with each record value, refreshed eligible set and the same batch counter
        mock_generate.assert_any_call({"event": 1}, {20}, counter=ANY)
        mock_generate.assert_any_call({"event": 2}, {20}, counter=ANY)
        self.assertEqual(mock_generate.call_count, 2)
        counters = [call.kwargs["counter"] for call in mock_generate.call_args_list]
        self.assertIsNotNone(counters[0])
        self.assertIs(counters[0], counters[1])

    @patch("services.web.risk.management.commands.gen_risk.RiskHandler.generate_risk")
    def test_process_record_forwards_to_handler(self, mock_generate):
        consumer = AuditEventKafkaRecordConsumer(
            consumer=self._build_consumer(), timeout_ms=1000, max_records=100, sleep_time=0.1
        )
        consumer.eligible_strategy_ids = {99}
        record = make_record("queue_test", 0, 1, value={"hello": "world"})
        consumer.process_record(record)
        mock_generate.assert_called_once_with({"hello": "world"}, {99}, counter=None)

    @staticmethod
    def _reported(delay_mock):
        """把异步任务的投递参数整理成 {(策略, 结果, 原因): 条数}。"""

        reported = {}
        for call in delay_mock.call_args_list:
            report_data = call.args[0]
            for record in report_data["data"]:
                dimension = record["dimension"]
                key = (dimension["strategy_id"], dimension["result"], dimension["reason"])
                reported[key] = reported.get(key, 0) + record["metrics"]["risk_event_process_count"]
        return reported

    @override_settings(LOG_EXPORT_STATUS_DATA_ID=123, LOG_EXPORT_STATUS_ACCESS_TOKEN="token")
    @patch("core.monitor.report_metric_to_bk_monitor.delay")
    @patch("services.web.risk.management.commands.gen_risk.RiskHandler.fetch_eligible_strategy_ids", return_value=set())
    def test_process_records_reports_metric_once_per_batch(self, _mock_fetch, delay_mock):
        now_ms = int(datetime.datetime.now().timestamp() * 1000)
        values = [
            {
                "strategy_id": 301,
                "raw_event_id": f"batch-{index}",
                "event_time": now_ms,
                "event_data": {},
                "event_evidence": "[]",
            }
            for index in (1, 2, 3)
        ]
        values[2]["strategy_id"] = 302
        values.append({"strategy_id": 301, "raw_event_id": "batch-manual", "manual_event_id": "manual-1"})
        records = [make_record("queue_test", 0, index + 1, value=value) for index, value in enumerate(values)]
        consumer = AuditEventKafkaRecordConsumer(
            consumer=self._build_consumer(), timeout_ms=1000, max_records=100, sleep_time=0.1
        )

        consumer.process_records(records)

        skipped = RiskEventProcessResult.SKIPPED.value
        self.assertEqual(delay_mock.call_count, 1)
        self.assertEqual(self._reported(delay_mock), {("301", skipped, ""): 2, ("302", skipped, ""): 1})

    @override_settings(LOG_EXPORT_STATUS_DATA_ID=123, LOG_EXPORT_STATUS_ACCESS_TOKEN="token")
    @patch("core.monitor.report_metric_to_bk_monitor.delay")
    @patch("services.web.risk.management.commands.gen_risk.RiskHandler.fetch_eligible_strategy_ids", return_value=set())
    def test_process_records_flushes_batch_counter_when_one_record_raises(self, _mock_fetch, delay_mock):
        now_ms = int(datetime.datetime.now().timestamp() * 1000)
        values = [
            {
                "strategy_id": 301,
                "raw_event_id": raw_event_id,
                "event_time": now_ms,
                "event_data": {},
                "event_evidence": "[]",
            }
            for raw_event_id in ("boom", "ok-1", "ok-2")
        ]
        records = [make_record("queue_test", 0, index + 1, value=value) for index, value in enumerate(values)]
        consumer = AuditEventKafkaRecordConsumer(
            consumer=self._build_consumer(), timeout_ms=1000, max_records=100, sleep_time=0.1
        )
        original_generate_risk = RiskHandler.generate_risk

        def flaky_generate_risk(handler, event, eligible_strategy_ids, manual=False, counter=None):
            if event.get("raw_event_id") == "boom":
                raise RuntimeError("boom")
            return original_generate_risk(handler, event, eligible_strategy_ids, manual=manual, counter=counter)

        with patch.object(RiskHandler, "generate_risk", flaky_generate_risk):
            consumer.process_records(records)

        skipped = RiskEventProcessResult.SKIPPED.value
        self.assertEqual(delay_mock.call_count, 1)
        self.assertEqual(self._reported(delay_mock), {("301", skipped, ""): 2})

    @override_settings(LOG_EXPORT_STATUS_DATA_ID=123, LOG_EXPORT_STATUS_ACCESS_TOKEN="token")
    @patch("core.connection.ping_db")
    @patch("core.monitor.report_metric_to_bk_monitor.delay")
    @patch("services.web.risk.management.commands.gen_risk.RiskHandler.fetch_eligible_strategy_ids", return_value=set())
    def test_process_reports_metric_once_for_all_partitions_in_poll(self, _mock_fetch, delay_mock, _mock_ping_db):
        now_ms = int(datetime.datetime.now().timestamp() * 1000)
        poll_result = {}
        for partition in (0, 1):
            poll_result[MockTopicPartition("queue_test", partition)] = [
                make_record(
                    "queue_test",
                    partition,
                    offset,
                    value={
                        "strategy_id": 400 + partition,
                        "raw_event_id": f"poll-{partition}-{offset}",
                        "event_time": now_ms,
                        "event_data": {},
                        "event_evidence": "[]",
                    },
                )
                for offset in range(1, 6)
            ]
        mock_consumer = MagicMock()
        mock_consumer.poll.side_effect = [poll_result, {}]
        consumer = AuditEventKafkaRecordConsumer(
            consumer=mock_consumer, timeout_ms=1000, max_records=100, sleep_time=0.01, sleep_wait=False
        )

        consumer.process()

        skipped = RiskEventProcessResult.SKIPPED.value
        self.assertEqual(delay_mock.call_count, 1)
        reported = self._reported(delay_mock)
        self.assertEqual(reported, {("400", skipped, ""): 5, ("401", skipped, ""): 5})
        self.assertEqual(sum(reported.values()), 10)

    @patch("services.web.risk.tasks.process_risk_ticket")
    @patch("services.web.risk.handlers.risk.RiskHandler.send_risk_notice")
    @patch("core.connection.ping_db")
    def test_process_creates_risk(self, mock_ping_db, mock_send_notice, mock_process_ticket):
        # Prepare strategies: one running, one disabled
        Strategy.objects.create(strategy_id=201, status=StrategyStatusChoices.RUNNING.value)
        Strategy.objects.create(strategy_id=202, status=StrategyStatusChoices.DISABLED.value)

        # Bind strategy 201 to a scene (required by create_risk)
        scene = Scene.objects.create(name="test-scene", status=SceneStatus.ENABLED)
        ResourceBinding.objects.create(
            resource_type=ResourceVisibilityType.STRATEGY,
            resource_id="201",
            binding_type=BindingType.SCENE_BINDING,
        ).binding_scenes.create(scene_id=scene.scene_id)

        now_ms = int(datetime.datetime.now().timestamp() * 1000)

        event_ok = {
            "strategy_id": 201,
            "raw_event_id": "k-001",
            "event_time": now_ms,
            "event_data": {},
            "event_evidence": "[]",
        }
        event_skip = {
            "strategy_id": 202,
            "raw_event_id": "k-002",
            "event_time": now_ms,
            "event_data": {},
            "event_evidence": "[]",
        }

        # Mock KafkaConsumer.poll to return our records then empty to exit
        records_batch = [
            make_record("queue_test", 0, 1, value=event_ok),
            make_record("queue_test", 0, 2, value=event_skip),
        ]
        mock_consumer = MagicMock()
        mock_consumer.poll.side_effect = [{MockTopicPartition("queue_test", 0): records_batch}, {}]

        consumer = AuditEventKafkaRecordConsumer(
            consumer=mock_consumer, timeout_ms=1000, max_records=100, sleep_time=0.01, sleep_wait=False
        )

        self.assertEqual(Risk.objects.count(), 0)
        consumer.process()  # should process our two records and then exit

        # Only the running strategy event should create a risk
        self.assertEqual(Risk.objects.filter(strategy_id=201, raw_event_id="k-001").count(), 1)
        self.assertEqual(Risk.objects.filter(strategy_id=202, raw_event_id="k-002").count(), 0)
