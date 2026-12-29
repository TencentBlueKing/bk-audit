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
from services.web.risk.handlers.ticket import (
    AutoProcess,
    CloseRisk,
    ConfirmRisk,
    CustomProcess,
    ForApprove,
    NewRisk,
    RiskExperienceRecord,
    TransOperator,
)
from services.web.risk.models import Risk, TicketNode
from services.web.risk.tasks import report_risk_stage_timings
from services.web.risk.utils.stage_timings import (
    record_confirmation,
    save_approval_times,
    summary,
)
from tests.test_risk.test_tickets.base import RiskContext, RuleContext, TicketTest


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
            self.assertEqual(summary(risk.strategy_id, day, day)[0]["count"], 0)
            with patch("django.utils.timezone.now", return_value=now), self.captureOnCommitCallbacks(
                execute=True
            ), patch("services.web.risk.tasks.process_one_risk.delay"):
                ConfirmRisk(risk_id=risk.pk, operator="admin").run(username="admin")
            self.assertEqual(summary(risk.strategy_id, day, day)[0]["p95"], 60)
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
            self.assertEqual(
                summary(risk.strategy_id, day, day),
                [{"stage": "dispatch", "count": 6, "p50": 30, "p90": 120, "p95": 120}],
            )
            self.assertEqual(
                summary(risk.strategy_id, day + timedelta(days=1), day + timedelta(days=1)),
                [{"stage": "dispatch", "count": 0, "p50": None, "p90": None, "p95": None}],
            )

    def test_direct_close_across_midnight(self):
        start = timezone.localtime().replace(hour=23, minute=59, second=0, microsecond=0)
        end = start + timedelta(minutes=2)
        with RiskContext({"event_time": start - timedelta(seconds=5)}) as risk, patch(
            "django.utils.timezone.now", return_value=start
        ) as clock:
            args = {"risk_id": risk.pk, "operator": "admin"}
            NewRisk(**args).run()
            clock.return_value = start + timedelta(seconds=30)
            RiskExperienceRecord(**args).run(description="note")
            TransOperator(**args).run(new_operators=["admin"])
            TicketNode.objects.create(
                risk_id=risk.pk, action="AutoProcess", is_test=True, timestamp=clock.return_value.timestamp()
            )
            clock.return_value = end
            CloseRisk(**args).run(description="close")
            rows = summary(risk.strategy_id, end.date(), end.date())
            self.assertEqual(
                rows,
                [
                    {"stage": "dispatch", "count": 0, "p50": None, "p90": None, "p95": None},
                    {"stage": "new_risk", "count": 1, "p50": 120, "p90": 120, "p95": 120},
                ],
            )

    @override_settings(LOG_EXPORT_STATUS_DATA_ID=1, LOG_EXPORT_STATUS_ACCESS_TOKEN="test", BKAPP_ENABLE_ITSM_V4=False)
    def test_stage_paths_and_batch_report(self):
        start = timezone.localtime().replace(hour=12, minute=0, second=0, microsecond=0)
        for approval in (True, False):
            with self.subTest(approval=approval), RuleContext(pa_info={"need_approve": approval}) as (pa, _), (
                RiskContext({"event_time": start - timedelta(seconds=5)})
            ) as risk, patch("django.utils.timezone.now", return_value=start) as clock:
                args = {"risk_id": risk.pk, "operator": "admin"}
                NewRisk(**args).run()
                clock.return_value = start + timedelta(seconds=10)

                def create_external_task(**kwargs):
                    clock.return_value += timedelta(seconds=3)
                    return {"task_id": "123"}

                if approval:
                    with patch(
                        "services.web.risk.handlers.ticket.resource.itsm.get_service_detail",
                        return_value={"fields": []},
                    ), patch(
                        "services.web.risk.handlers.ticket.api.bk_itsm.create_ticket",
                        side_effect=[{"sn": "one"}, {"sn": "two"}],
                    ), patch(
                        "services.web.risk.handlers.ticket.api.bk_itsm.ticket_approve_result",
                        return_value=[{"current_status": "FINISHED", "approve_result": False}],
                    ):
                        ForApprove(**args).run()
                        clock.return_value = start + timedelta(seconds=30)
                        CustomProcess(**args).run(custom_action="AutoProcess", pa_id=pa.id)
                        ForApprove(**args).run(pa_config={"pa_id": pa.id, "pa_params": {}})
                else:
                    with patch(
                        "services.web.risk.handlers.ticket.api.bk_sops.get_template_info",
                        return_value={"pipeline_tree": {"constants": {}}},
                    ), patch(
                        "services.web.risk.handlers.ticket.api.bk_sops.create_task", side_effect=create_external_task
                    ), patch(
                        "services.web.risk.handlers.ticket.api.bk_sops.start_task"
                    ), patch(
                        "services.web.risk.handlers.ticket.api.bk_sops.get_task_status",
                        return_value={"state": "RUNNING"},
                    ):
                        AutoProcess(**args).run()
                clock.return_value = start + timedelta(seconds=60)
                with patch("services.web.risk.handlers.ticket.resource.risk.force_revoke_auto_process"):
                    CloseRisk(**args).run(description="close")
                clock.return_value = start + timedelta(days=1)
                with patch("core.monitor.api.bk_monitor.report_metric", return_value={"results": [True]}) as send:
                    report_risk_stage_timings()
                send.assert_called_once()
                reported = {
                    item["dimension"]["stage"]: (
                        item["metrics"]["risk_stage_duration_count"],
                        item["metrics"]["risk_stage_duration_p50_seconds"],
                        item["metrics"]["risk_stage_duration_p95_seconds"],
                    )
                    for item in send.call_args.args[0]["data"]
                }
                expected = (
                    {"dispatch": (1, 5, 5), "new_risk": (1, 10, 10)}
                    if approval
                    else {"dispatch": (1, 5, 5), "new_risk": (1, 13, 13)}
                )
                if approval:
                    expected["approval"] = (2, 20, 30)
                self.assertEqual(reported, expected)

    def test_first_confirmation_and_late_details(self):
        now = timezone.now()
        with RiskContext() as risk:
            for action, method, expected in (
                ("AutoProcess", "callback", "callback"),
                ("ForApprove", "poll", "poll"),
                ("AutoProcess", "direct", "direct"),
                ("ForApprove", "unexpected", "unknown"),
            ):
                node = TicketNode.objects.create(risk_id=risk.pk, action=action, timestamp=now.timestamp())
                self.assertTrue(record_confirmation(node.pk, now, method))
                self.assertFalse(record_confirmation(node.pk, now + timedelta(seconds=1), "direct"))
                if action == "ForApprove":
                    save_approval_times(node.pk, now - timedelta(seconds=10), None)
                    save_approval_times(node.pk, now, now - timedelta(seconds=1))
                node.refresh_from_db()
                self.assertEqual((node.first_confirmed_at, node.sync_method), (now, expected))
                if action == "ForApprove":
                    self.assertEqual(
                        node.process_result["external_started_at"], (now - timedelta(seconds=10)).isoformat()
                    )
                    self.assertEqual(
                        node.process_result["external_finished_at"], (now - timedelta(seconds=1)).isoformat()
                    )
