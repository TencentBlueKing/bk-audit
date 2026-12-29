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

from datetime import timedelta
from unittest.mock import patch

from django.test import override_settings
from django.utils import timezone

from services.web.risk.constants import RiskStatus
from services.web.risk.handlers.ticket import ConfirmRisk, NewRisk
from services.web.risk.models import Risk
from services.web.risk.tasks import report_risk_stage_timings
from services.web.risk.utils.stage_timings import detail, summary
from tests.test_risk.test_tickets.base import RiskContext, TicketTest


class StageTimingTest(TicketTest):
    @override_settings(LOG_EXPORT_STATUS_DATA_ID=1, LOG_EXPORT_STATUS_ACCESS_TOKEN="test")
    def test_dispatch_and_daily_report(self):
        midnight = (timezone.localtime() + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
        dispatch = midnight + timedelta(seconds=1)
        day = dispatch.date()
        with RiskContext({"event_time": dispatch - timedelta(seconds=15)}) as risk, patch(
            "django.utils.timezone.now", return_value=dispatch
        ) as clock:
            NewRisk(risk_id=risk.pk, operator="admin").run()
            self.assertEqual(detail(risk.pk)[0].duration_seconds, 15)
            self.assertEqual(summary(risk.strategy_id, day, day)[0]["p95"], 15)
            Risk.objects.create(
                risk_id="second",
                raw_event_id="second",
                strategy_id=risk.strategy_id,
                created_at=risk.created_at,
                event_time=dispatch - timedelta(seconds=10),
                dispatched_at=dispatch + timedelta(seconds=5),
            )
            clock.return_value = midnight + timedelta(days=1, minutes=15)
            with patch(
                "core.monitor.api.bk_monitor.report_metric",
                side_effect=[{"results": [False]}, {"results": [True]}],
            ) as send:
                report_risk_stage_timings()
            self.assertEqual(send.call_count, 2)
            record = send.call_args.args[0]["data"][0]
            self.assertEqual(record["dimension"]["stage"], "dispatch")
            self.assertEqual(record["dimension"]["strategy_id"], str(risk.strategy_id))
            self.assertEqual(record["timestamp"], int((midnight + timedelta(days=1)).timestamp() * 1000) - 1)
            self.assertEqual(
                record["metrics"],
                {
                    "risk_stage_duration_count": 2,
                    "risk_stage_duration_p50_seconds": 15,
                    "risk_stage_duration_p90_seconds": 15,
                    "risk_stage_duration_p95_seconds": 15,
                },
            )

    @override_settings(LOG_EXPORT_STATUS_DATA_ID=1, LOG_EXPORT_STATUS_ACCESS_TOKEN="test")
    def test_report_retry_limit(self):
        now = timezone.localtime()
        with RiskContext({"event_time": now - timedelta(seconds=10)}) as risk, patch(
            "django.utils.timezone.now", return_value=now
        ) as clock, patch("core.monitor.api.bk_monitor.report_metric", return_value={"results": [False]}) as send:
            NewRisk(risk_id=risk.pk, operator="admin").run()
            clock.return_value = now + timedelta(days=1)
            with self.assertLogs("celery", level="ERROR") as logs:
                report_risk_stage_timings()
            self.assertEqual(send.call_count, 3)
            self.assertIn(
                f"[ReportRiskStageTimings] metric report failed, day={now.date()}, "
                f"strategy_id={risk.strategy_id}, attempts=3",
                logs.records[-1].getMessage(),
            )

    def test_confirmation_and_strategy_samples(self):
        now = timezone.localtime().replace(hour=12, minute=0, second=0, microsecond=0)
        day = now.date()
        with RiskContext({"event_time": now - timedelta(seconds=60), "status": RiskStatus.PENDING_CONFIRM}) as risk:
            self.assertIsNone(detail(risk.pk)[0].duration_seconds)
            with patch("django.utils.timezone.now", return_value=now), self.captureOnCommitCallbacks(
                execute=True
            ), patch("services.web.risk.tasks.process_one_risk.delay"):
                ConfirmRisk(risk_id=risk.pk, operator="admin").run(username="admin")
            self.assertEqual(detail(risk.pk)[0].duration_seconds, 60)
            for seconds in (10, 20, 30, -1, 90, 120):
                Risk.objects.create(
                    risk_id=str(seconds),
                    raw_event_id=str(seconds),
                    strategy_id=risk.strategy_id,
                    event_time=now - timedelta(seconds=seconds),
                    dispatched_at=now,
                    created_at=risk.created_at - timedelta(days=365) if seconds == 90 else risk.created_at,
                )
            Risk.objects.create(
                risk_id="missing",
                raw_event_id="missing",
                strategy_id=risk.strategy_id,
                event_time=now - timedelta(days=365),
                created_at=now - timedelta(days=365),
            )
            self.assertIsNone(detail("missing")[0].duration_seconds)
            self.assertEqual(
                summary(risk.strategy_id, day, day),
                [{"stage": "dispatch", "count": 6, "p50": 30, "p90": 120, "p95": 120}],
            )
            self.assertEqual(detail("120")[0].duration_seconds, 120)
            self.assertEqual(
                summary(risk.strategy_id, day + timedelta(days=1), day + timedelta(days=1)),
                [{"stage": "dispatch", "count": 0, "p50": None, "p90": None, "p95": None}],
            )
