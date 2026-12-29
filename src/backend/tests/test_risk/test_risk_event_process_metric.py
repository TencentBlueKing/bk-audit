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

import datetime
from unittest import mock

from django.test import TestCase, override_settings

from core.monitor import report_metric_to_bk_monitor
from services.web.risk.constants import RiskEventDropReason, RiskEventProcessResult
from services.web.risk.handlers.risk import RiskHandler
from services.web.risk.models import Risk
from services.web.risk.observability import (
    RiskEventProcessCounter,
    RiskEventProcessMetric,
    build_invalid_reason,
)
from services.web.risk.utils.stage_timings import detail
from services.web.scene.constants import ResourceVisibilityType
from services.web.scene.models import ResourceBinding, ResourceBindingScene, Scene
from services.web.strategy_v2.constants import StrategyStatusChoices
from services.web.strategy_v2.models import Strategy, StrategyRule

CREATED = RiskEventProcessResult.CREATED.value
UPDATED = RiskEventProcessResult.UPDATED.value
DROPPED = RiskEventProcessResult.DROPPED.value
SKIPPED = RiskEventProcessResult.SKIPPED.value
FAILED = RiskEventProcessResult.FAILED.value


@override_settings(LOG_EXPORT_STATUS_DATA_ID=123, LOG_EXPORT_STATUS_ACCESS_TOKEN="token")
class RiskEventProcessMetricTests(TestCase):
    """风险事件处理量指标：各出口的结果与原因、聚合上报、失败隔离。"""

    def setUp(self):
        self.now_ms = int(datetime.datetime.now().timestamp() * 1000)

    def _create_running_strategy(self, strategy_id):
        strategy = Strategy.objects.create(strategy_id=strategy_id, status=StrategyStatusChoices.RUNNING.value)
        scene = Scene.objects.create(name=f"Test Scene {strategy_id}")
        ResourceBindingScene.objects.create(
            binding=ResourceBinding.objects.create(
                resource_type=ResourceVisibilityType.STRATEGY,
                resource_id=str(strategy.strategy_id),
            ),
            scene=scene,
        )
        return strategy

    def _event(self, strategy_id=193, raw_event_id="raw-001", **overrides):
        event = {
            "strategy_id": strategy_id,
            "raw_event_id": raw_event_id,
            "event_time": self.now_ms,
            "event_data": {},
            "event_evidence": "[]",
        }
        event.update(overrides)
        return event

    def _reported(self):
        """把异步任务的投递参数整理成 {(策略, 结果, 原因): 条数}。"""

        reported = {}
        for call in report_metric_to_bk_monitor.delay.call_args_list:
            payload = call.args[0]
            for record in payload["data"]:
                dimension = record["dimension"]
                key = (dimension["strategy_id"], dimension["result"], dimension["reason"])
                reported[key] = reported.get(key, 0) + record["metrics"]["risk_event_process_count"]
        return reported

    @mock.patch("core.monitor.report_metric_to_bk_monitor.delay")
    def test_metric_declarations(self, _delay_mock):
        self.assertEqual(list(RiskEventProcessMetric.metric_fields), ["risk_event_process_count"])
        self.assertEqual(list(RiskEventProcessMetric.dimension_fields), ["strategy_id", "result", "reason"])

    @mock.patch("core.monitor.report_metric_to_bk_monitor.delay")
    def test_invalid_event_records_dropped_with_field_name(self, _delay_mock):
        RiskHandler().generate_risk(self._event(raw_event_id=None), set())

        self.assertEqual(self._reported(), {("193", DROPPED, "invalid_field.raw_event_id"): 1})
        self.assertEqual(Risk.objects.count(), 0)

    @mock.patch("core.monitor.report_metric_to_bk_monitor.delay")
    def test_invalid_event_with_multiple_fields_is_sorted_and_strategy_defaults_to_unknown(self, _delay_mock):
        event = self._event()
        del event["strategy_id"]
        event["raw_event_id"] = None

        RiskHandler().generate_risk(event, set())

        key = ("unknown", DROPPED, "invalid_field.raw_event_id+strategy_id")
        self.assertEqual(self._reported(), {key: 1})

    def test_build_invalid_reason_only_non_field_errors(self):
        from rest_framework.settings import api_settings

        errors = {api_settings.NON_FIELD_ERRORS_KEY: ["bad"]}
        self.assertEqual(build_invalid_reason(errors), RiskEventDropReason.INVALID_EVENT.value)

    @override_settings(ENABLE_PROCESS_RISK_TASK=True, ENABLE_MULTI_PROCESS_RISK=False)
    @mock.patch("core.monitor.report_metric_to_bk_monitor.delay")
    def test_new_risk_records_created(self, _delay_mock):
        self._create_running_strategy(193)
        eligible = RiskHandler.fetch_eligible_strategy_ids()

        RiskHandler().generate_risk(self._event(), eligible)

        self.assertEqual(self._reported(), {("193", CREATED, ""): 1})
        self.assertEqual(Risk.objects.count(), 1)
        self.assertIsNotNone(detail(Risk.objects.get().risk_id)[0].duration_seconds)

    @mock.patch("core.monitor.report_metric_to_bk_monitor.delay")
    def test_existing_risk_records_updated(self, _delay_mock):
        self._create_running_strategy(193)
        eligible = RiskHandler.fetch_eligible_strategy_ids()

        RiskHandler().generate_risk(self._event(), eligible)
        RiskHandler().generate_risk(self._event(), eligible)

        self.assertEqual(self._reported(), {("193", CREATED, ""): 1, ("193", UPDATED, ""): 1})
        self.assertEqual(Risk.objects.count(), 1)

    @mock.patch("core.monitor.report_metric_to_bk_monitor.delay")
    def test_disabled_strategy_records_skipped(self, _delay_mock):
        Strategy.objects.create(strategy_id=193, status=StrategyStatusChoices.DISABLED.value)
        eligible = RiskHandler.fetch_eligible_strategy_ids()

        RiskHandler().generate_risk(self._event(), eligible)

        self.assertEqual(self._reported(), {("193", SKIPPED, ""): 1})

    @mock.patch("core.monitor.report_metric_to_bk_monitor.delay")
    def test_deleted_rule_records_dropped(self, _delay_mock):
        self._create_running_strategy(193)
        eligible = RiskHandler.fetch_eligible_strategy_ids()

        RiskHandler().generate_risk(self._event(strategy_rule_id=999999), eligible)

        self.assertEqual(self._reported(), {("193", DROPPED, RiskEventDropReason.RULE_DELETED.value): 1})
        self.assertEqual(Risk.objects.count(), 0)

    @mock.patch("core.monitor.report_metric_to_bk_monitor.delay")
    def test_rule_of_another_strategy_records_dropped(self, _delay_mock):
        self._create_running_strategy(193)
        other = Strategy.objects.create(strategy_id=200, status=StrategyStatusChoices.RUNNING.value)
        rule = StrategyRule.objects.create(strategy=other, rule_name="rule of 200")
        eligible = RiskHandler.fetch_eligible_strategy_ids()

        RiskHandler().generate_risk(self._event(strategy_rule_id=rule.rule_id), eligible)

        self.assertEqual(self._reported(), {("193", DROPPED, RiskEventDropReason.RULE_MISMATCH.value): 1})

    @mock.patch("services.web.risk.whitelist.service.intercept_whitelist", return_value=True)
    @mock.patch("core.monitor.report_metric_to_bk_monitor.delay")
    def test_whitelist_records_dropped(self, _delay_mock, _whitelist_mock):
        self._create_running_strategy(193)
        eligible = RiskHandler.fetch_eligible_strategy_ids()

        RiskHandler().generate_risk(self._event(), eligible)

        self.assertEqual(self._reported(), {("193", DROPPED, RiskEventDropReason.WHITELIST_HIT.value): 1})
        self.assertEqual(Risk.objects.count(), 0)

    @mock.patch("services.web.risk.handlers.risk.ErrorMsgHandler")
    @mock.patch.object(RiskHandler, "_match_dispatch", side_effect=RuntimeError("boom"))
    @mock.patch("core.monitor.report_metric_to_bk_monitor.delay")
    def test_exception_records_failed_and_keeps_notice(self, _delay_mock, _dispatch_mock, notice_mock):
        self._create_running_strategy(193)
        eligible = RiskHandler.fetch_eligible_strategy_ids()

        RiskHandler().generate_risk(self._event(), eligible)

        self.assertEqual(self._reported(), {("193", FAILED, RiskEventDropReason.EXCEPTION.value): 1})
        notice_mock.return_value.send.assert_called_once()
        self.assertEqual(Risk.objects.count(), 0)

    @mock.patch("services.web.risk.handlers.risk.ErrorMsgHandler")
    @mock.patch.object(RiskHandler, "send_risk_notice", side_effect=RuntimeError("notice down"))
    @mock.patch("core.monitor.report_metric_to_bk_monitor.delay")
    def test_failure_after_risk_created_is_not_counted_twice(self, _delay_mock, _notice_mock, notice_handler_mock):
        self._create_running_strategy(193)
        eligible = RiskHandler.fetch_eligible_strategy_ids()

        RiskHandler().generate_risk(self._event(), eligible)

        # 风险单已经建出，只记 CREATED；通知失败走原有的异常通知，不重复记 FAILED
        self.assertEqual(self._reported(), {("193", CREATED, ""): 1})
        notice_handler_mock.return_value.send.assert_called_once()

    @mock.patch("core.monitor.report_metric_to_bk_monitor.delay")
    def test_batch_reports_once_with_aggregated_count(self, _delay_mock):
        events = [self._event(raw_event_id="a", strategy_id=193), self._event(raw_event_id="b", strategy_id=193)]
        events.append(self._event(raw_event_id="c", strategy_id=194))

        with mock.patch.object(RiskHandler, "load_events", return_value=events):
            RiskHandler().generate_risk_from_event(datetime.datetime.now(), datetime.datetime.now())

        # 策略 193、194 都不存在，三条事件都被跳过；同一策略的结果聚合成一条
        reported = self._reported()
        self.assertEqual(reported.get(("193", SKIPPED, "")), 2)
        self.assertEqual(reported.get(("194", SKIPPED, "")), 1)
        self.assertEqual(_delay_mock.call_count, 1)

    @mock.patch("core.monitor.report_metric_to_bk_monitor.delay")
    def test_generate_risk_without_events_does_not_report(self, _delay_mock):
        with mock.patch.object(RiskHandler, "load_events", return_value=[]):
            RiskHandler().generate_risk_from_event(datetime.datetime.now(), datetime.datetime.now())

        _delay_mock.assert_not_called()

    @mock.patch("core.monitor.report_metric_to_bk_monitor.delay")
    def test_payload_has_target_and_job_dimension(self, _delay_mock):
        RiskHandler().generate_risk(self._event(raw_event_id=None), set())

        record = _delay_mock.call_args.args[0]["data"][0]
        self.assertEqual(record["target"], "bk_audit")
        self.assertIn("job", record["dimension"])
        self.assertIn("timestamp", record)

    @mock.patch("core.monitor.report_metric_to_bk_monitor.delay", side_effect=RuntimeError("monitor down"))
    def test_report_failure_does_not_affect_risk_creation(self, _delay_mock):
        self._create_running_strategy(193)
        eligible = RiskHandler.fetch_eligible_strategy_ids()

        RiskHandler().generate_risk(self._event(), eligible)

        self.assertEqual(Risk.objects.count(), 1)

    @mock.patch("core.monitor.report_metric_to_bk_monitor.delay")
    def test_create_risk_without_counter_keeps_tuple_contract(self, _delay_mock):
        self._create_running_strategy(193)
        eligible = RiskHandler.fetch_eligible_strategy_ids()

        created, risk = RiskHandler().create_risk(self._event(), eligible)

        self.assertTrue(created)
        self.assertIsNotNone(risk)
        _delay_mock.assert_not_called()

    def test_counter_record_accepts_non_dict_event(self):
        counter = RiskEventProcessCounter()

        counter.record(None, FAILED, RiskEventDropReason.EXCEPTION.value)
        counter.record({"strategy_id": 193}, CREATED)

        self.assertEqual(
            dict(counter._counter),
            {("unknown", FAILED, RiskEventDropReason.EXCEPTION.value): 1, ("193", CREATED, ""): 1},
        )

    def test_counter_flush_is_idempotent(self):
        counter = RiskEventProcessCounter()
        counter.record({"strategy_id": 193}, DROPPED, "x")

        with mock.patch.object(RiskEventProcessMetric, "async_report", autospec=True) as report_mock:
            counter.flush()
            counter.flush()

        report_mock.assert_called_once()
        reported_metric = report_mock.call_args.args[0]
        self.assertEqual(reported_metric.records[0]["metrics"], {"risk_event_process_count": 1})
        self.assertEqual(reported_metric.records[0]["dimension"]["strategy_id"], "193")
