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
from unittest.mock import call, patch

from bk_resource import resource
from django.test import override_settings
from django.utils import timezone

from services.web.risk.constants import ItsmVersion, RiskStatus
from services.web.risk.handlers.ticket import (
    AutoProcess,
    CloseRisk,
    ConfirmRisk,
    CustomProcess,
    ForApprove,
    NewRisk,
    ReOpen,
    RiskExperienceRecord,
    TransOperator,
)
from services.web.risk.models import Risk, TicketNode
from services.web.risk.tasks import (
    fetch_approval_times,
    report_risk_stage_timings,
    sync_auto_result,
    sync_one_auto_result,
)
from services.web.risk.utils.stage_timings import (
    record_confirmation,
    save_approval_times,
    summary,
)
from tests.test_risk.test_tickets.base import (
    RiskContext,
    RuleContext,
    TicketTest,
    reported_stages,
)


class StageTimingTest(TicketTest):
    def _approval_node(self, risk, start, version, ticket):
        return TicketNode.objects.create(
            risk_id=risk.pk,
            action="ForApprove",
            timestamp=start.timestamp(),
            itsm_version=version,
            process_result={"ticket": ticket, "status": {"current_status": "RUNNING"}},
        )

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
            clock.return_value = midnight + timedelta(days=1, hours=1)
            with patch(
                "core.monitor.api.bk_monitor.report_metric",
                side_effect=[{"results": [False]}, {"results": [True]}],
            ) as send:
                report_risk_stage_timings()
            self.assertEqual(send.call_count, 2)
            record = send.call_args.args[0]["data"][0]
            self.assertEqual(record["dimension"]["stage"], "dispatch")
            self.assertEqual(record["dimension"]["strategy_id"], str(risk.strategy_id))
            self.assertEqual(record["dimension"]["stat_date"], day.isoformat())
            self.assertEqual(record["timestamp"], int(clock.return_value.timestamp() * 1000))
            self.assertEqual(
                record["metrics"],
                {
                    "risk_stage_duration_count": 2,
                    "risk_stage_duration_p50_seconds": 15,
                    "risk_stage_duration_p90_seconds": 15,
                    "risk_stage_duration_p95_seconds": 15,
                    "risk_stage_duration_p99_seconds": 15,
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
                logs.records[0].getMessage(),
            )
            self.assertIn("groups=1, accepted=0, report=failed", logs.output[-1])

    @override_settings(LOG_EXPORT_STATUS_DATA_ID=1, LOG_EXPORT_STATUS_ACCESS_TOKEN="test")
    def test_empty_and_interrupted_daily_scan(self):
        with patch("core.monitor.api.bk_monitor.report_metric") as send, self.assertLogs("celery") as logs:
            report_risk_stage_timings()
            self.assertIn("samples=0, groups=0, accepted=0, report=skipped", logs.output[-1])
            with patch("services.web.risk.tasks.stage_candidates", side_effect=RuntimeError), self.assertRaises(
                RuntimeError
            ):
                report_risk_stage_timings()
            self.assertIn("scan interrupted, batch=stage_timing", logs.output[-1])
            self.assertIsNotNone(logs.records[-1].exc_info)
            send.assert_not_called()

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
            for seconds in (10, 20, 30, *range(31, 45), -1, 90, 120):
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
                [{"stage": "dispatch", "count": 20, "p50": 37, "p90": 60, "p95": 90, "p99": 120}],
            )
            self.assertEqual(
                summary(risk.strategy_id, day + timedelta(days=1), day + timedelta(days=1)),
                [{"stage": "dispatch", "count": 0, "p50": None, "p90": None, "p95": None, "p99": None}],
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
                    {"stage": "dispatch", "count": 0, "p50": None, "p90": None, "p95": None, "p99": None},
                    {"stage": "new_risk", "count": 1, "p50": 120, "p90": 120, "p95": 120, "p99": 120},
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
                reported = {
                    stage: (
                        metrics["risk_stage_duration_count"],
                        metrics["risk_stage_duration_p50_seconds"],
                        metrics["risk_stage_duration_p95_seconds"],
                    )
                    for (stage, _), metrics in reported_stages().items()
                }
                expected = {"dispatch": (1, 5, 5), "new_risk": (1, 10, 10) if approval else (1, 13, 13)}
                if approval:
                    expected["approval"] = (2, 20, 30)
                self.assertEqual(reported, expected)

    @override_settings(LOG_EXPORT_STATUS_DATA_ID=1, LOG_EXPORT_STATUS_ACCESS_TOKEN="test")
    def test_sops_handoff_and_auto_close(self):
        noon = timezone.localtime().replace(hour=12, minute=0, second=0, microsecond=0)
        for state, auto_close, retry in (
            ("FINISHED", True, False),
            ("FINISHED", False, False),
            ("FAILED", True, False),
            ("FAILED", True, True),
        ):
            start = noon.replace(hour=23, minute=59, second=46) if state == "FAILED" else noon
            with (
                self.subTest(state=state, auto_close=auto_close, retry=retry),
                RuleContext(pa_info={"need_approve": False}, rule_info={"auto_close_risk": auto_close}),
                RiskContext({"event_time": start}) as risk,
                patch("django.utils.timezone.now", return_value=start) as clock,
                patch(
                    "services.web.risk.handlers.ticket.api.bk_sops.get_template_info",
                    return_value={"pipeline_tree": {"constants": {}}},
                ),
                patch("services.web.risk.handlers.ticket.api.bk_sops.create_task", return_value={"task_id": "123"}),
                patch("services.web.risk.handlers.ticket.api.bk_sops.start_task"),
                patch(
                    "services.web.risk.tasks.api.bk_sops.get_task_status", return_value={"state": "RUNNING"}
                ) as query,
                patch("services.web.risk.tasks.process_one_risk.delay"),
            ):
                args = {"risk_id": risk.pk, "operator": "admin"}
                NewRisk(**args).run()
                clock.return_value = start + timedelta(seconds=1)
                AutoProcess(**args).run()
                node = TicketNode.objects.get(risk_id=risk.pk, action="AutoProcess")
                clock.return_value = start + timedelta(seconds=12)
                query.return_value = {
                    "state": state,
                    "start_time": start.isoformat(),
                    "finish_time": (start + timedelta(seconds=10)).isoformat(),
                }
                sync_one_auto_result(str(node.pk))
                clock.return_value = start + timedelta(seconds=15)
                AutoProcess(**args, trigger_node_id=str(node.pk)).run()
                risk.refresh_from_db()
                expected = {"auto": 14, "execution": 10, "sync": 2}
                if state == "FINISHED" and auto_close:
                    self.assertEqual(risk.status, RiskStatus.CLOSED)
                    expected["wait_close"] = 3
                    expected["auto_close"] = 5
                else:
                    self.assertEqual(risk.status, RiskStatus.AWAIT_PROCESS)
                    handoff_day = clock.return_value.date()
                    rows = summary(risk.strategy_id, handoff_day, handoff_day)
                    self.assertEqual({row["stage"]: row["p95"] for row in rows if row["stage"] == "auto"}, {"auto": 14})
                    clock.return_value += timedelta(hours=1)
                    if retry:
                        resumed = clock.return_value
                        query.return_value["children"] = {"step": {"id": "step", "state": "FAILED"}}
                        success = {
                            "state": "FINISHED",
                            "finish_time": (resumed + timedelta(seconds=10)).isoformat(),
                            "children": {
                                "step": {"id": "step", "state": "FINISHED", "start_time": resumed.isoformat()}
                            },
                        }

                        def retry_result(**kwargs):
                            if clock.return_value == resumed:
                                return query.return_value
                            clock.return_value = resumed + timedelta(seconds=12)
                            return success

                        def operate_node(**kwargs):
                            clock.return_value += timedelta(milliseconds=500)

                        query.side_effect = retry_result
                        with (
                            patch(
                                "services.web.risk.resources.risk.api.bk_sops.get_node_data",
                                return_value={"inputs": {}},
                            ),
                            patch(
                                "services.web.risk.resources.risk.api.bk_sops.operate_node", side_effect=operate_node
                            ),
                            patch("services.web.risk.resources.risk.get_request_username", return_value="admin"),
                            patch("services.web.risk.resources.risk.sync_auto_result.apply_async"),
                        ):
                            resource.risk.retry_auto_process.perform_request({"risk_id": risk.pk, "node_id": node.pk})
                        clock.return_value = resumed + timedelta(seconds=15)
                        AutoProcess(**args, trigger_node_id=str(node.pk)).run()
                        risk.refresh_from_db()
                        self.assertEqual(risk.status, RiskStatus.CLOSED)
                        expected.update(auto=15, wait_close=3, auto_close=5)
                        rows = summary(risk.strategy_id, handoff_day, resumed.date())
                        self.assertEqual(
                            [(row["count"], row["p50"], row["p95"]) for row in rows if row["stage"] == "auto"],
                            [(2, 14, 15)],
                        )
                    else:
                        CloseRisk(**args).run(description="manual")
                    expected["manual_wait"] = 3600
                    expected["wait_handoff"] = 3
                clock.return_value += timedelta(days=1)
                reported = {
                    stage: metrics["risk_stage_duration_p95_seconds"]
                    for (stage, _), metrics in reported_stages().items()
                    if stage in ("auto", "execution", "sync", "wait_close", "auto_close", "wait_handoff", "manual_wait")
                }
                if state == "FAILED" and not retry:
                    self.assertEqual(reported, {"auto": 14, "manual_wait": 3600, "wait_handoff": 3})
                else:
                    self.assertEqual(reported, expected)

    @override_settings(LOG_EXPORT_STATUS_DATA_ID=1, LOG_EXPORT_STATUS_ACCESS_TOKEN="test")
    def test_reopen_and_run_package_again(self):
        start = timezone.localtime().replace(hour=9, minute=0, second=0, microsecond=0)
        reopened = start + timedelta(hours=5)
        execution = reopened + timedelta(minutes=5)
        with (
            RuleContext(pa_info={"need_approve": False}, rule_info={"auto_close_risk": True}) as (pa, _),
            RiskContext({"event_time": start - timedelta(seconds=5)}) as risk,
            patch("django.utils.timezone.now", return_value=start) as clock,
            patch(
                "services.web.risk.handlers.ticket.api.bk_sops.get_template_info",
                return_value={"pipeline_tree": {"constants": {}}},
            ),
            patch("services.web.risk.handlers.ticket.api.bk_sops.create_task", return_value={"task_id": "reopened"}),
            patch("services.web.risk.handlers.ticket.api.bk_sops.start_task"),
            patch("services.web.risk.tasks.api.bk_sops.get_task_status", return_value={"state": "RUNNING"}) as query,
            patch("services.web.risk.tasks.process_one_risk.delay"),
        ):
            args = {"risk_id": risk.pk, "operator": "admin"}
            NewRisk(**args).run()
            clock.return_value = start + timedelta(minutes=10)
            CloseRisk(**args).run(description="first close")
            clock.return_value = reopened
            ReOpen(**args).run(new_operators=["admin"])
            clock.return_value = execution
            AutoProcess(**args).run(pa_config={"pa_id": pa.id, "pa_params": {}, "auto_close_risk": True})
            node = TicketNode.objects.get(risk_id=risk.pk, action="AutoProcess")
            query.return_value = {
                "state": "FINISHED",
                "start_time": execution.isoformat(),
                "finish_time": (execution + timedelta(seconds=10)).isoformat(),
            }
            clock.return_value = execution + timedelta(seconds=12)
            sync_one_auto_result(str(node.pk))
            clock.return_value = execution + timedelta(seconds=15)
            AutoProcess(**args, trigger_node_id=str(node.pk)).run()
            risk.refresh_from_db()
            self.assertEqual(risk.status, RiskStatus.CLOSED)
            clock.return_value = start + timedelta(days=1)
            records = reported_stages()
            self.assertEqual(
                {
                    key: (row["risk_stage_duration_count"], row["risk_stage_duration_p95_seconds"])
                    for key, row in records.items()
                },
                {
                    ("dispatch", ""): (1, 5),
                    ("new_risk", ""): (1, 600),
                    ("manual_wait", ""): (1, 300),
                    ("auto", ""): (1, 15),
                    ("execution", ""): (1, 10),
                    ("sync", "poll"): (1, 2),
                    ("wait_close", ""): (1, 3),
                    ("auto_close", ""): (1, 5),
                },
            )

    def test_retry_history_on_intermediate_day(self):
        middle = timezone.localtime().replace(hour=10, minute=0, second=0, microsecond=0)
        start, last = middle - timedelta(days=1), middle + timedelta(days=1)
        with RiskContext({"dispatched_at": start, "event_time": start}) as risk:
            TicketNode.objects.create(
                risk_id=risk.pk,
                action="AutoProcess",
                timestamp=start.timestamp(),
                process_result={
                    "last_retry_at": last.timestamp(),
                    "retry_history": [
                        {"manual_handoff_at": at.isoformat(), "resumed_at": (at + timedelta(days=1)).timestamp()}
                        for at in (start, middle)
                    ],
                    "status": {"state": "RUNNING"},
                },
            )
            rows = summary(risk.strategy_id, middle.date(), middle.date())
            self.assertEqual({r["stage"]: r["count"] for r in rows if r["count"]}, {"manual_wait": 1, "auto": 1})

    def test_first_confirmation_and_late_details(self):
        now = timezone.now()
        with RiskContext() as risk:
            node = self._approval_node(risk, now, ItsmVersion.V3, {"sn": "one"})
            self.assertTrue(record_confirmation(node.pk, now, "unexpected"))
            self.assertFalse(record_confirmation(node.pk, now + timedelta(seconds=1), "direct"))
            save_approval_times(node.pk, now - timedelta(seconds=10), None)
            save_approval_times(node.pk, now, now - timedelta(seconds=1))
            node.refresh_from_db()
            self.assertEqual((node.first_confirmed_at, node.sync_method), (now, "unknown"))
            self.assertEqual(node.process_result["external_started_at"], (now - timedelta(seconds=10)).isoformat())
            self.assertEqual(node.process_result["external_finished_at"], (now - timedelta(seconds=1)).isoformat())

    @override_settings(LOG_EXPORT_STATUS_DATA_ID=1, LOG_EXPORT_STATUS_ACCESS_TOKEN="test")
    def test_itsm_v3_times_follow_first_confirmation(self):
        start = timezone.localtime().replace(hour=12, minute=0, second=0, microsecond=0)
        confirmed = start + timedelta(seconds=25)
        with RiskContext({"dispatched_at": start, "event_time": start, "status": RiskStatus.FOR_APPROVE}) as risk:
            for method, details, recovered in (
                ("callback", [{}], True),
                ("callback", [TimeoutError(), {}], True),
                ("direct", [{"current_status": "RUNNING"}, {}], True),
                ("poll", [{"end_at": None}, {"create_at": None}], True),
                ("poll", [{"sn": "other"}], False),
                ("poll", [{"current_status": "FAILED"}], False),
                ("poll", [TimeoutError()] * 4, False),
            ):
                node = self._approval_node(risk, start, ItsmVersion.V3, {"sn": method})
                status = {"current_status": "FINISHED", "approve_result": method == "callback"}
                ticket_info = {
                    "sn": method,
                    "current_status": "FINISHED",
                    "update_at": (start + timedelta(seconds=24)).isoformat(),
                }
                ticket_info.update(create_at=start.isoformat(), end_at=(start + timedelta(seconds=20)).isoformat())
                responses = [dict(ticket_info, **item) if isinstance(item, dict) else item for item in details]
                with (
                    patch("services.web.risk.tasks.api.bk_itsm.ticket_approve_result", return_value=[status]),
                    patch("services.web.risk.tasks.api.bk_itsm.get_ticket_info", side_effect=responses) as fetch,
                    patch.object(fetch_approval_times, "apply_async") as retry,
                    patch("services.web.risk.tasks.logger_celery") as log,
                    patch("services.web.risk.tasks.fetch_approval_times.delay", side_effect=fetch_approval_times.run),
                    patch("services.web.risk.tasks.process_one_risk.delay"),
                    patch("django.utils.timezone.now", return_value=confirmed) as clock,
                ):
                    with self.captureOnCommitCallbacks(execute=True):
                        if method == "direct":
                            sync_auto_result(node_id=str(node.pk))
                        else:
                            sync_one_auto_result(str(node.pk), sync_method=method)
                            clock.return_value += timedelta(seconds=2)
                            sync_one_auto_result(str(node.pk))
                        fetch.assert_not_called()
                    for delay in (5, 15, 30)[: len(responses) - 1]:
                        retry.assert_called_once()
                        self.assertEqual(retry.call_args.kwargs["countdown"], delay)
                        clock.return_value += timedelta(seconds=delay)
                        kwargs = retry.call_args.kwargs["kwargs"]
                        retry.reset_mock()
                        fetch_approval_times.run(**kwargs)
                    retry.assert_not_called()
                self.assertEqual(fetch.call_args_list, [call(sn=method)] * len(responses))
                if not recovered:
                    self.assertIn(str(node.pk), log.method_calls[-1].args)
                    self.assertIn(method, log.method_calls[-1].args)
                node.refresh_from_db()
                self.assertEqual((node.first_confirmed_at, node.sync_method), (confirmed, method))
                TicketNode.objects.create(
                    risk_id=risk.pk,
                    action="CloseRisk",
                    timestamp=(start + timedelta(seconds=40)).timestamp(),
                )
                with patch("django.utils.timezone.now", return_value=start + timedelta(days=1)):
                    reported = {
                        key: metrics["risk_stage_duration_p95_seconds"] for key, metrics in reported_stages().items()
                    }
                self.assertEqual(reported[("approval", "")], 40)
                if recovered:
                    self.assertEqual(reported[("approval_external", "")], 20)
                    self.assertEqual(reported[("approval_sync", method)], 5)
                else:
                    self.assertNotIn(("approval_sync", method), reported)
                    self.assertNotIn(("approval_external", ""), reported)
                TicketNode.objects.filter(risk_id=risk.pk).delete()

            node = self._approval_node(risk, start, ItsmVersion.V3, {"sn": "pending"})
            with (
                patch("services.web.risk.tasks.api.bk_itsm.ticket_approve_result") as query,
                patch("services.web.risk.tasks.process_one_risk.delay"),
                self.captureOnCommitCallbacks() as callbacks,
            ):
                for state in ("RUNNING", "TERMINATED"):
                    query.return_value = [{"current_status": state}]
                    sync_one_auto_result(str(node.pk))
                    node.refresh_from_db()
                    self.assertEqual(node.first_confirmed_at is None, state == "RUNNING")
                    rows = summary(risk.strategy_id, start.date(), start.date())
                    self.assertFalse(any(row["stage"].startswith("approval") for row in rows))
            self.assertFalse(callbacks)

    def test_itsm_v4_uses_end_at_and_preserves_first_confirmation(self):
        start = timezone.localtime().replace(hour=15, minute=38, second=51, microsecond=0)
        end = start + timedelta(seconds=51, microseconds=931800)
        confirmed = start + timedelta(seconds=55)
        detail = {
            "id": "v4-ticket",
            "status": "finished",
            "approve_result": True,
            "created_at": start.strftime("%Y-%m-%d %H:%M:%S"),
            "end_at": end.isoformat(),
            "updated_at": (start + timedelta(seconds=52)).isoformat(),
        }
        with RiskContext({"status": RiskStatus.FOR_APPROVE}) as risk:
            node = self._approval_node(risk, start, ItsmVersion.V4, {"id": detail["id"]})
            with (
                patch("services.web.risk.handlers.ticket.api.bk_itsm_v4.ticket_detail", return_value=detail),
                patch("services.web.risk.tasks.process_one_risk.delay"),
                patch("services.web.risk.tasks.fetch_approval_times.delay") as fetch,
                patch("django.utils.timezone.now", return_value=confirmed) as clock,
                self.captureOnCommitCallbacks(execute=True),
            ):
                sync_one_auto_result(str(node.pk), sync_method="callback")
                clock.return_value += timedelta(seconds=10)
                sync_one_auto_result(str(node.pk))
            fetch.assert_not_called()
            node.refresh_from_db()
            self.assertEqual((node.first_confirmed_at, node.sync_method), (confirmed, "callback"))
            rows = summary(risk.strategy_id, start.date(), start.date())
            self.assertEqual(
                {(row["stage"], row.get("sync_method", "")): row["p95"] for row in rows if row["count"]},
                {("approval_external", ""): 51.9318, ("approval_sync", "callback"): 3.0682},
            )
