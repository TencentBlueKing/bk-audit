# -*- coding: utf-8 -*-
"""回调接入后的周期兜底候选与回调幂等测试。"""

import datetime
import time
from typing import Optional
from unittest import mock

from bk_resource import resource
from django.conf import settings
from django.test import override_settings
from django.utils import timezone

from apps.sops.constants import SOPSTaskStatus
from core.exceptions import RiskStatusInvalid
from services.web.risk.constants import ItsmVersion, RiskStatus, TicketNodeStatus
from services.web.risk.handlers.ticket import AutoProcess
from services.web.risk.models import Risk, TicketNode
from services.web.risk.tasks import (
    _build_process_risk_candidates,
    _build_process_task_kwargs,
    apply_sops_task_callback,
    fetch_approval_times,
    process_one_risk,
    refresh_auto_process_detail,
    report_risk_flow_anomalies,
    report_risk_stage_timings,
    sync_auto_result,
    sync_one_auto_result,
)
from services.web.risk.utils.stage_timings import summary
from services.web.strategy_v2.models import Strategy
from tests.base import TestCase
from tests.test_risk.test_tickets.base import reported_stages

LONG_TERM_DATA_ERROR = "task[id=old-task] add node name error: 'NoneType' object has no attribute 'data'"


class CursorCache:
    def __init__(self):
        self.store = {}

    def get(self, key, default=None):
        return self.store.get(key, default)

    def set(self, key, value, timeout=None):
        self.store[key] = value

    def delete(self, key):
        self.store.pop(key, None)

    def add(self, key, value, timeout=None):
        if key in self.store:
            return False
        self.store[key] = value
        return True


class CallbackReconcileTest(TestCase):
    def setUp(self):
        super().setUp()
        self.strategy = Strategy.objects.create(
            namespace=settings.DEFAULT_NAMESPACE,
            strategy_name="callback-reconcile",
            is_formal=True,
        )

    def _create_risk(self, status: str, raw_event_id: str, strategy=None) -> Risk:
        return Risk.objects.create(
            strategy=strategy or self.strategy,
            raw_event_id=raw_event_id,
            event_time=datetime.datetime.now(),
            event_data={},
            event_type=[],
            status=status,
        )

    def _create_node(
        self,
        risk: Risk,
        action: str,
        *,
        status: str = str(TicketNodeStatus.RUNNING),
        process_result=None,
        callback_token: str = "",
        last_synced_at=None,
        timestamp: Optional[float] = None,
    ) -> TicketNode:
        return TicketNode.objects.create(
            risk_id=risk.risk_id,
            operator="admin",
            action=action,
            timestamp=timezone.now().timestamp() if timestamp is None else timestamp,
            time="2026-12-18 00:00:00",
            process_result=process_result or {},
            status=status,
            callback_token=callback_token,
            last_synced_at=last_synced_at,
        )

    def test_process_candidates_only_keep_local_rescue(self):
        now = timezone.now()
        new_risk = self._create_risk(RiskStatus.NEW, "new-risk")
        approve_fresh = self._create_risk(RiskStatus.FOR_APPROVE, "approve-fresh")
        self._create_node(
            approve_fresh,
            "ForApprove",
            callback_token="t1",
            last_synced_at=now,
        )
        approve_stale = self._create_risk(RiskStatus.FOR_APPROVE, "approve-stale")
        self._create_node(
            approve_stale,
            "ForApprove",
            callback_token="t2",
            last_synced_at=now - datetime.timedelta(hours=3),
        )
        approve_finished = self._create_risk(RiskStatus.FOR_APPROVE, "approve-finished")
        self._create_node(
            approve_finished,
            "ForApprove",
            status=TicketNodeStatus.FINISHED,
            callback_token="t3",
            last_synced_at=now,
        )
        approve_missing = self._create_risk(RiskStatus.FOR_APPROVE, "approve-missing")
        auto_fresh = self._create_risk(RiskStatus.AUTO_PROCESS, "auto-fresh")
        self._create_node(
            auto_fresh,
            "AutoProcess",
            callback_token="t4",
            last_synced_at=now,
        )
        auto_legacy_running = self._create_risk(RiskStatus.AUTO_PROCESS, "auto-legacy")
        self._create_node(auto_legacy_running, "AutoProcess", callback_token="")
        auto_finished = self._create_risk(RiskStatus.AUTO_PROCESS, "auto-finished")
        self._create_node(
            auto_finished,
            "AutoProcess",
            status=TicketNodeStatus.FINISHED,
            callback_token="t5",
            last_synced_at=now,
        )
        auto_old_running_new_finished = self._create_risk(RiskStatus.AUTO_PROCESS, "auto-old-running-new-finished")
        self._create_node(
            auto_old_running_new_finished,
            "AutoProcess",
            status=TicketNodeStatus.RUNNING,
            timestamp=1,
        )
        new_finished = self._create_node(
            auto_old_running_new_finished,
            "AutoProcess",
            status=TicketNodeStatus.FINISHED,
            timestamp=2,
        )

        candidates = _build_process_risk_candidates()
        candidate_ids = set(candidates.values_list("risk_id", flat=True))
        self.assertEqual(
            candidate_ids,
            {
                new_risk.risk_id,
                approve_finished.risk_id,
                approve_missing.risk_id,
                auto_finished.risk_id,
                auto_old_running_new_finished.risk_id,
            },
        )
        candidate = candidates.get(risk_id=auto_old_running_new_finished.risk_id)
        self.assertEqual(str(candidate.latest_task_id), str(new_finished.id))
        self.assertEqual(
            _build_process_task_kwargs(candidate)["trigger_node_id"],
            str(new_finished.id),
        )
        self.assertNotIn(approve_fresh.risk_id, candidate_ids)
        self.assertNotIn(approve_stale.risk_id, candidate_ids)
        self.assertNotIn(auto_fresh.risk_id, candidate_ids)
        self.assertNotIn(auto_legacy_running.risk_id, candidate_ids)

    @override_settings(LOG_EXPORT_STATUS_DATA_ID=1, LOG_EXPORT_STATUS_ACCESS_TOKEN="test")
    def test_flow_anomaly_snapshot(self):
        now = timezone.now()
        stale = now - datetime.timedelta(minutes=31)
        risk = self._create_risk(RiskStatus.AUTO_PROCESS, "failed")
        nodes = [
            self._create_node(
                risk,
                "AutoProcess",
                last_synced_at=stale,
                process_result={"task": {"task_id": str(i)}, "status": {"state": "RUNNING"}},
            )
            for i in range(2)
        ]
        approval = self._create_risk(RiskStatus.FOR_APPROVE, "approval")
        approval_node = self._create_node(
            approval, "ForApprove", last_synced_at=now, process_result={"ticket": {"id": "approval"}}
        )
        TicketNode.objects.filter(pk=approval_node.pk).update(itsm_version="v4")
        test_node = self._create_node(risk, "AutoProcess", last_synced_at=stale)
        TicketNode.objects.filter(pk=test_node.pk).update(is_test=True)
        self._create_node(
            approval,
            "ForApprove",
            status=TicketNodeStatus.FINISHED,
            timestamp=now.timestamp() - 1,
            process_result={"status": {"current_status": "FINISHED"}},
        )
        pending = self._create_risk(RiskStatus.AUTO_PROCESS, "pending")
        self._create_node(pending, "AutoProcess", last_synced_at=now)
        pending_node = self._create_node(
            pending,
            "AutoProcess",
            status=TicketNodeStatus.FINISHED,
            timestamp=now.timestamp() + 1,
            process_result={"status": {"state": "FINISHED"}},
        )
        self._create_node(
            self._create_risk(RiskStatus.AWAIT_PROCESS, "manual"),
            "AutoProcess",
            status=TicketNodeStatus.FINISHED,
            process_result={"status": {"state": "FINISHED"}},
        )
        with (
            mock.patch("django.utils.timezone.now", return_value=now) as clock,
            mock.patch("services.web.risk.tasks.flush_task_metrics"),
            mock.patch("services.web.risk.tasks.api.bk_sops.get_task_status", side_effect=TimeoutError) as query,
            mock.patch("core.monitor.api.bk_monitor.report_metric", return_value={"results": [True]}) as send,
            mock.patch("services.web.risk.tasks.get_itsm_ticket_status", side_effect=TimeoutError) as itsm,
        ):
            sync_one_auto_result(str(approval_node.pk))
            for node in nodes:
                sync_one_auto_result(str(node.pk))
                sync_one_auto_result(str(node.pk))
            with self.assertLogs("celery") as logs:
                report_risk_flow_anomalies()
            details = [line for line in logs.output if "[RiskFlowAnomaly]" in line]
            self.assertEqual(len(details), 3)
            self.assertIn(f"reason=flow_pending risk_id={pending.pk} node_id={pending_node.pk}", details[-1])
            for reason in ("sync_failed", "sync_stale"):
                line = next(line for line in details if f"reason={reason}" in line)
                for node in nodes:
                    self.assertIn(f"risk_id={risk.pk} node_id={node.pk}", line)
            send.assert_called_once()
            self.assertEqual(
                {r["dimension"]["reason"]: r["metrics"] for r in send.call_args.args[0]["data"]},
                {
                    "sync_failed": {"risk_flow_anomaly_node_count": 2, "risk_flow_anomaly_risk_count": 1},
                    "sync_stale": {"risk_flow_anomaly_node_count": 2, "risk_flow_anomaly_risk_count": 1},
                    "flow_pending": {"risk_flow_anomaly_node_count": 1, "risk_flow_anomaly_risk_count": 1},
                },
            )
            sync_one_auto_result(str(approval_node.pk))
            report_risk_flow_anomalies()
            failures = next(
                r["metrics"] for r in send.call_args.args[0]["data"] if r["dimension"]["reason"] == "sync_failed"
            )
            self.assertEqual(failures, {"risk_flow_anomaly_node_count": 3, "risk_flow_anomaly_risk_count": 2})
            clock.return_value += datetime.timedelta(minutes=1)
            itsm.side_effect = None
            itsm.return_value = {"current_status": "RUNNING"}
            sync_one_auto_result(str(approval_node.pk))
            query.side_effect = None
            query.return_value = {"state": "RUNNING"}
            for node in nodes:
                sync_one_auto_result(str(node.pk))
            pending.status = RiskStatus.AWAIT_PROCESS
            pending.save(update_fields=["status"])
            with self.assertLogs("celery") as logs:
                report_risk_flow_anomalies()
            self.assertIn("samples=0, groups=3, accepted=3, report=accepted", logs.output[-1])
            self.assertNotIn("[RiskFlowAnomaly]", "".join(logs.output))
            self.assertEqual(len(send.call_args.args[0]["data"]), 3)
            self.assertTrue(all(not any(r["metrics"].values()) for r in send.call_args.args[0]["data"]))
            send.return_value = {"results": [{"result": False}]}
            with self.assertLogs("celery", level="ERROR") as logs:
                report_risk_flow_anomalies()
            self.assertIn("groups=3, accepted=0, report=failed", logs.output[-1])

    @override_settings(LOG_EXPORT_STATUS_DATA_ID=1, LOG_EXPORT_STATUS_ACCESS_TOKEN="test")
    def test_flow_pending_only_counts_latest_formal_node(self):
        now = timezone.now().timestamp()
        approval = self._create_risk(RiskStatus.FOR_APPROVE, "tied-approval")
        approvals = [
            self._create_node(
                approval,
                "ForApprove",
                timestamp=now,
                status=TicketNodeStatus.FINISHED,
                process_result={"status": {"current_status": "FINISHED"}},
            )
            for _ in range(2)
        ]
        test_node = self._create_node(approval, "AutoProcess", timestamp=now + 1)
        TicketNode.objects.filter(pk=test_node.pk).update(is_test=True)
        retry = self._create_risk(RiskStatus.AUTO_PROCESS, "retry")
        self._create_node(
            retry,
            "AutoProcess",
            timestamp=now,
            status=TicketNodeStatus.FINISHED,
            process_result={"status": {"state": "FAILED"}},
        )
        self._create_node(retry, "AutoProcess", timestamp=now + 1, process_result={"execution_round": 2})
        with (
            mock.patch("services.web.risk.tasks.flush_task_metrics"),
            mock.patch("core.monitor.api.bk_monitor.report_metric", return_value={"results": [True]}) as send,
            self.assertLogs("celery") as logs,
        ):
            report_risk_flow_anomalies()
        pending = next(row for row in send.call_args.args[0]["data"] if row["dimension"]["reason"] == "flow_pending")
        self.assertEqual(pending["metrics"], {"risk_flow_anomaly_node_count": 1, "risk_flow_anomaly_risk_count": 1})
        self.assertIn(f"risk_id={approval.pk} node_id={max(node.pk for node in approvals)}", "\n".join(logs.output))

    @override_settings(LOG_EXPORT_STATUS_DATA_ID=1, LOG_EXPORT_STATUS_ACCESS_TOKEN="test")
    def test_anomaly_log_splits_large_groups(self):
        risk = self._create_risk(RiskStatus.AUTO_PROCESS, "stale")
        stale = timezone.now() - datetime.timedelta(minutes=31)
        TicketNode.objects.bulk_create(
            [
                TicketNode(
                    risk_id=risk.pk, action="AutoProcess", timestamp=stale.timestamp(), status=TicketNodeStatus.RUNNING
                )
                for _ in range(101)
            ]
        )
        with (
            mock.patch("services.web.risk.tasks.flush_task_metrics"),
            mock.patch("core.monitor.api.bk_monitor.report_metric", return_value={"results": [True]}),
            self.assertLogs("celery") as logs,
        ):
            report_risk_flow_anomalies()
        sizes = [line.count("node_id=") for line in logs.output if "[RiskFlowAnomaly] reason=sync_stale" in line]
        self.assertEqual(sizes, [100, 1])

    @override_settings(LOG_EXPORT_STATUS_DATA_ID=1, LOG_EXPORT_STATUS_ACCESS_TOKEN="test")
    def test_task_trace_counts_queue_wait_and_overdue_separately(self):
        risk = self._create_risk(RiskStatus.AUTO_PROCESS, "trace")
        node = self._create_node(
            risk,
            "AutoProcess",
            process_result={"task": {"task_id": "sops-1"}, "status": {"state": "RUNNING"}, "execution_round": 2},
        )
        with (
            mock.patch("services.web.risk.observability.cache") as cache,
            mock.patch("services.web.risk.observability.time") as clock,
            mock.patch("celery.Task.apply_async") as publish,
            mock.patch("services.web.risk.tasks.api.bk_sops.get_task_status") as query,
            mock.patch("services.web.risk.tasks.process_one_risk.delay"),
            mock.patch("core.monitor.api.bk_monitor.report_metric", return_value={"results": [True]}) as send,
            self.assertLogs("celery", level="INFO") as logs,
        ):
            cache.make_key.return_value = f"test:flow:{node.pk}"
            clock.perf_counter.side_effect = [0, 0.01, 1, 1.5, 2, 2.01, 3, 3.5]
            for delay, result in ((0, TimeoutError()), (10, {"state": "FAILED"})):
                clock.time.return_value = 100
                sync_one_auto_result.apply_async(kwargs={"node_id": str(node.pk)}, countdown=delay)
                headers = publish.call_args.kwargs["headers"]
                clock.time.return_value = 103 + delay
                query.side_effect = [result]
                sync_one_auto_result.apply(kwargs={"node_id": str(node.pk)}, headers=headers).get()
            report_risk_flow_anomalies()
            records = send.call_args.args[0]["data"]
            self.assertIn("samples=6, groups=6, accepted=6, report=accepted", logs.output[-1])
            report_risk_flow_anomalies()
            self.assertIn("scan complete, batch=flow_task", logs.output[-1])
            self.assertIn("samples=0, groups=0, accepted=0, report=skipped", logs.output[-1])
            self.assertEqual(
                {
                    (r["dimension"]["schedule"], r["dimension"]["phase"], r["dimension"]["outcome"]): (
                        r["metrics"]["risk_flow_task_count"],
                        r["metrics"]["risk_flow_task_duration_ms"],
                    )
                    for r in records
                },
                {
                    ("immediate", "published", "success"): (1, 10),
                    ("immediate", "started", "success"): (1, 3000),
                    ("immediate", "completed", "sync_failed"): (1, 500),
                    ("delayed", "published", "success"): (1, 10),
                    ("delayed", "started", "success"): (1, 3000),
                    ("delayed", "completed", "execution_failed"): (1, 500),
                },
            )
            self.assertTrue(
                any(
                    f"risk_id={risk.pk} node_id={node.pk} execution_round=2 external_id=sops-1" in line
                    for line in logs.output
                )
            )

    @override_settings(LOG_EXPORT_STATUS_DATA_ID=1, LOG_EXPORT_STATUS_ACCESS_TOKEN="test")
    def test_approval_detail_trace(self):
        risk = self._create_risk(RiskStatus.FOR_APPROVE, "approval-trace")
        node = self._create_node(risk, "ForApprove", process_result={"ticket": {"sn": "sn1"}})
        TicketNode.objects.filter(pk=node.pk).update(itsm_version=ItsmVersion.V3)
        status = {"current_status": "FINISHED"}
        detail = dict(status, sn="sn1", create_at="2026-12-01 10:00:00", end_at="2026-12-01 10:01:00")
        with (
            mock.patch("services.web.risk.tasks.api.bk_itsm.ticket_approve_result", return_value=[status]),
            mock.patch("services.web.risk.tasks.api.bk_itsm.get_ticket_info", return_value=detail),
            mock.patch("services.web.risk.tasks.process_one_risk.delay"),
            mock.patch("services.web.risk.observability._record"),
            mock.patch("celery.Task.apply_async") as publish,
            self.assertLogs("celery", level="INFO") as logs,
        ):
            with self.captureOnCommitCallbacks(execute=True):
                sync_one_auto_result(str(node.pk))
            options = publish.call_args.kwargs
            self.assertEqual(options["kwargs"]["node_id"], str(node.pk))
            fetch_approval_times.apply(kwargs=options["kwargs"], headers=options["headers"]).get()
            self.assertIn(f"risk_id={risk.pk} node_id={node.pk} execution_round=1 external_id=sn1", logs.output[-1])

    def test_sync_candidates_skip_fresh_callback_nodes(self):
        now = timezone.now()
        risk = self._create_risk(RiskStatus.AUTO_PROCESS, "sync-risk")
        legacy = self._create_node(risk, "AutoProcess", callback_token="")
        fresh = self._create_node(
            risk,
            "AutoProcess",
            callback_token="fresh-token",
            last_synced_at=now,
            timestamp=(now - datetime.timedelta(hours=2)).timestamp(),
        )
        stale = self._create_node(
            risk,
            "AutoProcess",
            callback_token="stale-token",
            last_synced_at=now - datetime.timedelta(hours=2),
        )
        null_stale = self._create_node(
            risk,
            "AutoProcess",
            callback_token="null-stale-token",
            last_synced_at=None,
            timestamp=(now - datetime.timedelta(hours=2)).timestamp(),
        )
        null_fresh = self._create_node(
            risk,
            "AutoProcess",
            callback_token="null-fresh-token",
            last_synced_at=None,
            timestamp=now.timestamp(),
        )
        finished_stale = self._create_node(
            risk,
            "AutoProcess",
            status=TicketNodeStatus.FINISHED,
            callback_token="finished-token",
            last_synced_at=now - datetime.timedelta(hours=2),
        )

        with mock.patch("services.web.risk.tasks.sync_one_auto_result.apply_async") as mock_dispatch:
            sync_auto_result()

        dispatched_ids = {call.kwargs["kwargs"]["node_id"] for call in mock_dispatch.call_args_list}
        self.assertEqual(dispatched_ids, {legacy.id, stale.id, null_stale.id})
        self.assertNotIn(fresh.id, dispatched_ids)
        self.assertNotIn(null_fresh.id, dispatched_ids)
        self.assertNotIn(finished_stale.id, dispatched_ids)

    def test_apply_sops_callback_idempotent_and_records_sync_time(self):
        risk = self._create_risk(RiskStatus.AUTO_PROCESS, "callback-risk")
        node = self._create_node(
            risk,
            "AutoProcess",
            callback_token="callback-token",
            last_synced_at=None,
        )
        node.process_result = {
            "task": {"task_id": "task-1"},
            "status": {"state": "RUNNING"},
            "failure_hint": "old failure",
        }
        node.save(update_fields=["process_result"])

        with (
            mock.patch("services.web.risk.tasks._schedule_callback_detail_refresh") as mock_refresh,
            mock.patch("services.web.risk.tasks.process_one_risk.delay") as mock_process,
        ):
            apply_sops_task_callback(str(node.id), callback_success=True)
            apply_sops_task_callback(str(node.id), callback_success=False)

        node.refresh_from_db()
        self.assertEqual(node.status, TicketNodeStatus.FINISHED)
        self.assertEqual(node.process_result["status"]["state"], "FINISHED")
        self.assertNotIn("failure_hint", node.process_result)
        self.assertIsNotNone(node.last_synced_at)
        mock_refresh.assert_called_once_with(str(node.id), 0)
        mock_process.assert_called_once_with(risk_id=risk.risk_id, trigger_node_id=str(node.id))

    @override_settings(LOG_EXPORT_STATUS_DATA_ID=1, LOG_EXPORT_STATUS_ACCESS_TOKEN="test")
    def test_sops_timing_by_sync_method(self):
        start = timezone.localtime().replace(hour=12, minute=0, second=0, microsecond=0)
        finish = start + datetime.timedelta(seconds=10)
        status = {"state": "FINISHED", "start_time": start.isoformat(), "finish_time": finish.isoformat()}
        with (
            mock.patch("django.utils.timezone.now", return_value=finish) as clock,
            mock.patch("services.web.risk.tasks.api.bk_sops.get_task_status", return_value=status),
            mock.patch("services.web.risk.tasks.process_one_risk.delay"),
            mock.patch("services.web.risk.tasks._schedule_callback_detail_refresh"),
        ):
            for method, delay in (("callback", 2), ("poll", 60), ("direct", 4)):
                risk = self._create_risk(RiskStatus.AUTO_PROCESS, method)
                node = self._create_node(
                    risk,
                    "AutoProcess",
                    timestamp=start.timestamp(),
                    process_result={"task": {"task_id": method}, "status": {"state": "RUNNING"}},
                )
                clock.return_value = finish + datetime.timedelta(seconds=delay)
                if method == "callback":
                    apply_sops_task_callback(str(node.id), True)
                    clock.return_value += datetime.timedelta(seconds=20)
                    refresh_auto_process_detail(str(node.id))
                elif method == "poll":
                    sync_one_auto_result(str(node.id))
                    apply_sops_task_callback(str(node.id), True)
                else:
                    sync_auto_result(node_id=str(node.id))
                close = self._create_node(
                    risk, "CloseRisk", timestamp=(finish + datetime.timedelta(seconds=90)).timestamp()
                )
                close.extra = {"auto_close": True}
                close.save(update_fields=["extra"])
            clock.return_value = start + datetime.timedelta(days=1)
            records = reported_stages()
        self.assertEqual(
            {
                key: (metrics["risk_stage_duration_count"], metrics["risk_stage_duration_p95_seconds"])
                for key, metrics in records.items()
            },
            {
                ("auto", ""): (3, 100),
                ("execution", ""): (3, 10),
                ("sync", "callback"): (1, 2),
                ("sync", "poll"): (1, 60),
                ("sync", "direct"): (1, 4),
                ("wait_close", ""): (3, 88),
                ("auto_close", ""): (3, 90),
            },
        )

    @override_settings(LOG_EXPORT_STATUS_DATA_ID=1, LOG_EXPORT_STATUS_ACCESS_TOKEN="test")
    def test_daily_report_after_cross_midnight_poll(self):
        midnight = timezone.localtime().replace(hour=0, minute=0, second=0, microsecond=0)
        start = midnight - datetime.timedelta(minutes=5)
        finish = midnight - datetime.timedelta(minutes=1)
        risk = self._create_risk(RiskStatus.AUTO_PROCESS, "lost-callback")
        node = self._create_node(
            risk,
            "AutoProcess",
            callback_token="lost-callback",
            timestamp=start.timestamp(),
            last_synced_at=start,
            process_result={"task": {"task_id": "123"}, "status": {"state": "RUNNING"}},
        )
        status = {"state": "FINISHED", "start_time": start.isoformat(), "finish_time": finish.isoformat()}
        with (
            mock.patch("django.utils.timezone.now", return_value=midnight + datetime.timedelta(minutes=15)) as clock,
            mock.patch("services.web.risk.tasks.sync_one_auto_result.apply_async") as dispatch,
            mock.patch("services.web.risk.tasks.api.bk_sops.get_task_status", return_value=status),
            mock.patch("services.web.risk.tasks.process_one_risk.delay"),
        ):
            sync_auto_result()
            dispatch.assert_not_called()
            clock.return_value = midnight + datetime.timedelta(minutes=30)
            sync_auto_result()
            dispatch.assert_called_once()
            self.assertEqual(dispatch.call_args.kwargs["kwargs"], {"node_id": node.pk})
            sync_one_auto_result(**dispatch.call_args.kwargs["kwargs"])
            for day, key, seconds in ((0, ("execution", ""), 240), (1, ("sync", "poll"), 1860)):
                clock.return_value = midnight + datetime.timedelta(days=day, hours=1)
                records = reported_stages()
                self.assertEqual(set(records), {key})
                self.assertEqual(records[key]["risk_stage_duration_count"], 1)
                self.assertEqual(records[key]["risk_stage_duration_p95_seconds"], seconds)

    @override_settings(LOG_EXPORT_STATUS_DATA_ID=1, LOG_EXPORT_STATUS_ACCESS_TOKEN="test")
    def test_late_poll_recalculates_execution_day(self):
        midnight = timezone.localtime().replace(hour=0, minute=0, second=0, microsecond=0)
        finish = midnight - datetime.timedelta(minutes=1)
        with (
            mock.patch("django.utils.timezone.now", return_value=finish) as clock,
            mock.patch("services.web.risk.tasks.api.bk_sops.get_task_status") as query,
            mock.patch("services.web.risk.tasks.process_one_risk.delay"),
            mock.patch("core.monitor.api.bk_monitor.report_metric", return_value={"results": [None]}) as send,
        ):

            def create_task(seconds):
                start = finish - datetime.timedelta(seconds=seconds)
                node = self._create_node(
                    self._create_risk(RiskStatus.AUTO_PROCESS, str(seconds)),
                    "AutoProcess",
                    timestamp=start.timestamp(),
                    process_result={"task": {"task_id": str(seconds)}},
                )
                return str(node.pk), {
                    "state": "FINISHED",
                    "start_time": start.isoformat(),
                    "finish_time": finish.isoformat(),
                }

            on_time, query.return_value = create_task(30)
            late, late_status = create_task(10)
            sync_one_auto_result(on_time)
            clock.return_value = midnight + datetime.timedelta(hours=1)
            report_risk_stage_timings()
            first = send.call_args.args[0]["data"]
            execution = next(row for row in first if row["dimension"]["stage"] == "execution")
            self.assertEqual(execution["metrics"]["risk_stage_duration_count"], 1)
            clock.return_value += datetime.timedelta(minutes=5)
            query.return_value = late_status
            sync_one_auto_result(late)
            clock.return_value += datetime.timedelta(days=1)
            for _ in range(2):
                send.reset_mock()
                report_risk_stage_timings()
                rows = [row for call in send.call_args_list for row in call.args[0]["data"]]
                samples = {
                    (row["dimension"]["stat_date"], row["dimension"]["stage"]): (
                        row["metrics"]["risk_stage_duration_count"],
                        row["metrics"]["risk_stage_duration_p50_seconds"],
                    )
                    for row in rows
                }
                self.assertEqual(len(rows), 3)
                self.assertEqual({row["timestamp"] for row in rows}, {int(clock.return_value.timestamp() * 1000)})
                self.assertEqual(
                    samples,
                    {
                        (finish.date().isoformat(), "execution"): (2, 10),
                        (finish.date().isoformat(), "sync"): (1, 0),
                        (midnight.date().isoformat(), "sync"): (1, 3960),
                    },
                )
                clock.return_value += datetime.timedelta(minutes=1)

    @override_settings(LOG_EXPORT_STATUS_DATA_ID=1, LOG_EXPORT_STATUS_ACCESS_TOKEN="test")
    def test_late_detail_recalculates_auto_close_day(self):
        midnight = timezone.localtime().replace(hour=0, minute=0, second=0, microsecond=0)
        start = midnight - datetime.timedelta(minutes=2)
        finish = midnight - datetime.timedelta(seconds=20)
        risk = self._create_risk(RiskStatus.CLOSED, "late-auto-close")
        node = self._create_node(
            risk, "AutoProcess", timestamp=start.timestamp(), process_result={"task": {"task_id": "123"}}
        )
        close = self._create_node(risk, "CloseRisk", timestamp=midnight.timestamp() + 10)
        close.extra = {"auto_close": True}
        close.save(update_fields=["extra"])
        detail = {"state": "FINISHED", "start_time": start.isoformat(), "finish_time": finish.isoformat()}
        with (
            mock.patch("django.utils.timezone.now", return_value=midnight - datetime.timedelta(seconds=10)) as clock,
            mock.patch("services.web.risk.tasks.process_one_risk.delay"),
            mock.patch("services.web.risk.tasks.refresh_auto_process_detail.apply_async"),
            mock.patch("services.web.risk.tasks.api.bk_sops.get_task_status", return_value=detail),
            mock.patch("core.monitor.api.bk_monitor.report_metric", return_value={"results": [None]}) as send,
        ):
            apply_sops_task_callback(str(node.pk), True, 1)
            clock.return_value = midnight + datetime.timedelta(days=1, hours=1)
            report_risk_stage_timings()
            self.assertNotIn("auto_close", [row["dimension"]["stage"] for row in send.call_args.args[0]["data"]])
            clock.return_value += datetime.timedelta(minutes=5)
            refresh_auto_process_detail(str(node.pk))
            clock.return_value += datetime.timedelta(days=1)
            send.reset_mock()
            report_risk_stage_timings()
            self.assertEqual(
                [
                    (r["dimension"]["stat_date"], r["metrics"]["risk_stage_duration_p95_seconds"])
                    for call in send.call_args_list
                    for r in call.args[0]["data"]
                    if r["dimension"]["stage"] == "auto_close"
                ],
                [(midnight.date().isoformat(), 30)],
            )

    def test_sops_cross_day_without_close(self):
        midnight = timezone.localtime().replace(hour=0, minute=0, second=0, microsecond=0)
        start = midnight - datetime.timedelta(days=1, seconds=5)
        risk = self._create_risk(RiskStatus.AUTO_PROCESS, "cross-day")
        node = self._create_node(risk, "AutoProcess", timestamp=start.timestamp())
        node.process_result = {
            "status": {
                "state": "FINISHED",
                "start_time": start.isoformat(),
                "finish_time": (midnight - datetime.timedelta(seconds=1)).isoformat(),
            }
        }
        node.first_confirmed_at = midnight
        node.sync_method = "poll"
        node.save()
        for day, expected in (
            (midnight.date() - datetime.timedelta(days=1), {"execution": 86404}),
            (midnight.date(), {"sync": 1}),
        ):
            rows = summary(self.strategy.strategy_id, day, day)
            self.assertEqual({row["stage"]: row["p95"] for row in rows if row["count"]}, expected)

        node.process_result["status"].pop("start_time")
        node.duration = 10
        node.save(update_fields=["process_result", "duration"])
        rows = summary(self.strategy.strategy_id, midnight.date() - datetime.timedelta(days=1), midnight.date())
        self.assertEqual({row["stage"]: row["p95"] for row in rows if row["count"]}, {"execution": 10, "sync": 1})

    def test_local_save_error_does_not_trigger_long_term_cleanup(self):
        risk = self._create_risk(RiskStatus.AUTO_PROCESS, "long-term-local-save")
        old_dt = timezone.now() - datetime.timedelta(days=400)
        Risk.objects.filter(pk=risk.pk).update(created_at=old_dt)
        node = self._create_node(
            risk,
            "AutoProcess",
            callback_token="",
            timestamp=old_dt.timestamp(),
        )
        node.process_result = {"task": {"task_id": "old-task"}, "status": {"state": "RUNNING"}}
        node.save(update_fields=["process_result"])

        cache = CursorCache()
        with (
            mock.patch("services.web.risk.tasks.cache", cache),
            mock.patch(
                "services.web.risk.tasks.api.bk_sops.get_task_status",
                mock.Mock(return_value={"state": SOPSTaskStatus.RUNNING.value}),
            ),
            mock.patch.object(TicketNode, "save", side_effect=RuntimeError("db failed")),
            mock.patch("services.web.risk.tasks.api.bk_sops.operate_task") as mock_revoke,
            mock.patch("services.web.risk.tasks.CloseRisk") as mock_close,
        ):
            for _ in range(settings.PROCESS_RISK_MAX_RETRY):
                sync_one_auto_result(str(node.id))

        mock_revoke.assert_not_called()
        mock_close.assert_not_called()
        self.assertNotIn(f"risk:sync_one_fail:{node.id}", cache.store)
        node.refresh_from_db()
        self.assertEqual(node.status, TicketNodeStatus.RUNNING)

    def test_stale_callback_round_ignored_and_new_success_closes(self):
        risk = self._create_risk(RiskStatus.AUTO_PROCESS, "callback-round")
        node = self._create_node(risk, "AutoProcess", callback_token="round-token")
        node.process_result = {
            "task": {"task_id": "task-round"},
            "status": {"state": SOPSTaskStatus.RUNNING.value},
            "execution_round": 2,
            "last_retry_at": timezone.now().timestamp(),
        }
        node.save(update_fields=["process_result"])

        with (
            mock.patch("services.web.risk.tasks.api.bk_sops.get_task_status") as mock_get,
            mock.patch("services.web.risk.tasks._schedule_callback_detail_refresh") as mock_refresh,
            mock.patch("services.web.risk.tasks.process_one_risk.delay") as mock_process,
        ):
            apply_sops_task_callback(str(node.id), callback_success=False, execution_round=1)
            node.refresh_from_db()
            self.assertEqual(node.status, TicketNodeStatus.RUNNING)
            mock_get.assert_not_called()
            mock_process.assert_not_called()

            apply_sops_task_callback(str(node.id), callback_success=True, execution_round=2)

        node.refresh_from_db()
        self.assertEqual(node.status, TicketNodeStatus.FINISHED)
        self.assertEqual(node.process_result["status"]["state"], "FINISHED")
        mock_refresh.assert_called_once_with(str(node.id), 0)
        mock_process.assert_called_once_with(risk_id=risk.risk_id, trigger_node_id=str(node.id))

    def test_late_failure_callback_after_retry_requeries_source(self):
        risk = self._create_risk(RiskStatus.AUTO_PROCESS, "callback-late-failure")
        node = self._create_node(risk, "AutoProcess", callback_token="late-token")
        node.process_result = {
            "task": {"task_id": "task-late"},
            "status": {"state": SOPSTaskStatus.RUNNING.value},
            "execution_round": 2,
            "last_retry_at": timezone.now().timestamp(),
        }
        node.save(update_fields=["process_result"])

        with (
            mock.patch(
                "services.web.risk.tasks.api.bk_sops.get_task_status",
                mock.Mock(return_value={"state": SOPSTaskStatus.RUNNING.value}),
            ) as mock_get,
            mock.patch("services.web.risk.tasks.process_one_risk.delay") as mock_process,
        ):
            apply_sops_task_callback(str(node.id), callback_success=False, execution_round=2)

        mock_get.assert_called_once_with(task_id="task-late", bk_biz_id=settings.DEFAULT_BK_BIZ_ID)
        mock_process.assert_not_called()
        node.refresh_from_db()
        self.assertEqual(node.status, TicketNodeStatus.RUNNING)
        self.assertEqual(node.process_result["status"]["state"], "RUNNING")

    def test_legacy_retry_history_without_retry_time_skips_cleanup(self):
        risk = self._create_risk(RiskStatus.AUTO_PROCESS, "legacy-retry-history")
        old_dt = timezone.now() - datetime.timedelta(days=400)
        Risk.objects.filter(pk=risk.pk).update(created_at=old_dt)
        node = self._create_node(
            risk,
            "AutoProcess",
            callback_token="",
            timestamp=old_dt.timestamp(),
        )
        node.process_result = {
            "task": {"task_id": "old-task"},
            "status": {"state": "RUNNING"},
            "retry_history": [{"state": "FAILED", "operator": "admin", "attempts": []}],
        }
        node.save(update_fields=["process_result"])

        cache = CursorCache()
        with (
            mock.patch("services.web.risk.tasks.cache", cache),
            mock.patch(
                "services.web.risk.tasks.api.bk_sops.get_task_status",
                side_effect=RuntimeError(LONG_TERM_DATA_ERROR),
            ),
            mock.patch("services.web.risk.tasks.api.bk_sops.operate_task") as mock_revoke,
            mock.patch("services.web.risk.tasks.CloseRisk") as mock_close,
        ):
            for _ in range(settings.PROCESS_RISK_MAX_RETRY):
                sync_one_auto_result(str(node.id))

        mock_revoke.assert_not_called()
        mock_close.assert_not_called()
        node.refresh_from_db()
        self.assertEqual(node.status, TicketNodeStatus.RUNNING)

    def test_finished_new_approval_blocks_old_package_cleanup(self):
        risk = self._create_risk(RiskStatus.FOR_APPROVE, "finished-approval")
        old_dt = timezone.now() - datetime.timedelta(days=400)
        Risk.objects.filter(pk=risk.pk).update(created_at=old_dt)
        old_node = self._create_node(
            risk,
            "AutoProcess",
            callback_token="",
            timestamp=old_dt.timestamp(),
        )
        old_node.process_result = {"task": {"task_id": "old-task"}, "status": {"state": "RUNNING"}}
        old_node.save(update_fields=["process_result"])
        approval = self._create_node(
            risk,
            "ForApprove",
            status=TicketNodeStatus.FINISHED,
            callback_token="approval-token",
            timestamp=timezone.now().timestamp(),
        )
        approval.process_result = {"ticket": {"id": "ticket-new"}}
        approval.save(update_fields=["process_result"])

        cache = CursorCache()
        with (
            mock.patch("services.web.risk.tasks.cache", cache),
            mock.patch(
                "services.web.risk.tasks.api.bk_sops.get_task_status",
                side_effect=RuntimeError(LONG_TERM_DATA_ERROR),
            ),
            mock.patch("services.web.risk.tasks.api.bk_sops.operate_task") as mock_revoke,
            mock.patch("services.web.risk.tasks.CloseRisk") as mock_close,
        ):
            for _ in range(settings.PROCESS_RISK_MAX_RETRY):
                sync_one_auto_result(str(old_node.id))

        mock_revoke.assert_not_called()
        mock_close.assert_not_called()
        old_node.refresh_from_db()
        self.assertEqual(old_node.status, TicketNodeStatus.RUNNING)

    def test_task_not_found_does_not_expire_other_running_task(self):
        risk = self._create_risk(RiskStatus.AUTO_PROCESS, "task-not-found-multi")
        old_dt = timezone.now() - datetime.timedelta(days=400)
        Risk.objects.filter(pk=risk.pk).update(created_at=old_dt)
        missing_node = self._create_node(
            risk,
            "AutoProcess",
            callback_token="",
            timestamp=old_dt.timestamp(),
        )
        missing_node.process_result = {"task": {"task_id": "missing-task"}, "status": {"state": "RUNNING"}}
        missing_node.save(update_fields=["process_result"])
        running_node = self._create_node(
            risk,
            "AutoProcess",
            callback_token="",
            timestamp=old_dt.timestamp() - 1,
        )
        running_node.process_result = {"task": {"task_id": "running-task"}, "status": {"state": "RUNNING"}}
        running_node.save(update_fields=["process_result"])

        missing_error = RuntimeError(
            "数据不存在错误: 数据不存在错误, 错误内容 TaskFlowInstance(id=1089311) does not exist. | process_exception"
        )
        cache = CursorCache()
        with (
            mock.patch("services.web.risk.tasks.cache", cache),
            mock.patch(
                "services.web.risk.tasks.api.bk_sops.get_task_status",
                side_effect=[missing_error, missing_error, missing_error, {"state": "RUNNING"}],
            ),
            mock.patch(
                "services.web.risk.tasks.api.bk_sops.operate_task",
                side_effect=RuntimeError("revoke failed"),
            ) as mock_revoke,
            mock.patch("services.web.risk.tasks.CloseRisk") as mock_close,
        ):
            for _ in range(settings.PROCESS_RISK_MAX_RETRY):
                sync_one_auto_result(str(missing_node.id))

        self.assertEqual(mock_revoke.call_args.kwargs["task_id"], "running-task")
        mock_close.assert_not_called()
        missing_node.refresh_from_db()
        running_node.refresh_from_db()
        self.assertEqual(missing_node.status, TicketNodeStatus.RUNNING)
        self.assertEqual(running_node.status, TicketNodeStatus.RUNNING)

    def test_sync_terminal_conflict_keeps_confirmed_success(self):
        risk = self._create_risk(RiskStatus.AUTO_PROCESS, "sync-terminal-conflict")
        node = self._create_node(risk, "AutoProcess", callback_token="token")
        node.process_result = {"task": {"task_id": "task-1"}, "status": {"state": "FINISHED"}}
        node.status = TicketNodeStatus.FINISHED
        node.save(update_fields=["process_result", "status"])

        with (
            mock.patch(
                "services.web.risk.tasks.api.bk_sops.get_task_status",
                mock.Mock(return_value={"state": "FAILED"}),
            ),
            mock.patch("services.web.risk.tasks.process_one_risk.delay") as mock_process,
        ):
            sync_one_auto_result(str(node.id))

        node.refresh_from_db()
        self.assertEqual(node.status, TicketNodeStatus.FINISHED)
        self.assertEqual(node.process_result["status"]["state"], "FINISHED")
        mock_process.assert_not_called()

    def test_auto_process_refresh_respects_retry_grace(self):
        risk = self._create_risk(RiskStatus.AUTO_PROCESS, "auto-process-retry-grace")
        node = self._create_node(risk, "AutoProcess", callback_token="token")
        node.process_result = {
            "task": {"task_id": "task-grace"},
            "status": {"state": "RUNNING"},
            "execution_round": 2,
            "last_retry_at": timezone.now().timestamp(),
        }
        node.save(update_fields=["process_result"])
        handler = AutoProcess(risk.risk_id, "admin")
        with mock.patch(
            "services.web.risk.handlers.ticket.api.bk_sops.get_task_status",
            mock.Mock(return_value={"state": "FAILED"}),
        ):
            result = handler._refresh_existing_task()

        self.assertEqual(result, {"status": {"state": "RUNNING"}})
        self.assertEqual(handler._reused_task_node.id, node.id)
        node.refresh_from_db()
        self.assertEqual(node.status, TicketNodeStatus.RUNNING)

    def test_retry_post_query_success_triggers_flow(self):
        risk = self._create_risk(RiskStatus.AUTO_PROCESS, "retry-post-query-finished")
        node = self._create_node(risk, "AutoProcess", callback_token="retry-token3", last_synced_at=timezone.now())
        start = timezone.localtime().replace(hour=12, minute=0, second=0, microsecond=0)
        previous_start = start - datetime.timedelta(hours=1)
        failed_status = {
            "state": SOPSTaskStatus.FAILED.value,
            "children": {
                "node1": {
                    "id": "node1",
                    "state": SOPSTaskStatus.FAILED.value,
                    "start_time": previous_start.isoformat(),
                },
            },
        }
        node.process_result = {"task": {"task_id": "task-retry3"}, "status": failed_status}
        node.first_confirmed_at = timezone.now() - datetime.timedelta(hours=1)
        node.sync_method = "callback"
        node.save(update_fields=["process_result", "first_confirmed_at", "sync_method"])
        finish = start + datetime.timedelta(seconds=10)
        latest = {
            "state": "FINISHED",
            "start_time": previous_start.isoformat(),
            "finish_time": finish.isoformat(),
            "children": {"node1": {"id": "node1", "state": "FINISHED", "start_time": start.isoformat()}},
        }
        responses = iter([failed_status, latest])

        def query(**kwargs):
            status = next(responses)
            if status is latest:
                clock.return_value = finish + datetime.timedelta(seconds=2)
            return status

        def operate_node(**kwargs):
            clock.return_value = start + datetime.timedelta(milliseconds=500)

        with (
            mock.patch("django.utils.timezone.now", return_value=start + datetime.timedelta(milliseconds=100)) as clock,
            mock.patch(
                "services.web.risk.resources.risk.api.bk_sops.get_task_status",
                side_effect=query,
            ),
            mock.patch(
                "services.web.risk.resources.risk.api.bk_sops.get_node_data",
                mock.Mock(return_value={"inputs": {}}),
            ),
            mock.patch("services.web.risk.resources.risk.api.bk_sops.operate_node", side_effect=operate_node),
            mock.patch("services.web.risk.resources.risk.sync_auto_result.apply_async"),
            mock.patch(
                "services.web.risk.resources.risk.get_request_username",
                return_value="tester",
            ),
            mock.patch("services.web.risk.resources.risk.process_one_risk.delay") as mock_process,
        ):
            resource.risk.retry_auto_process.perform_request({"risk_id": risk.risk_id, "node_id": node.id})

        node.refresh_from_db()
        self.assertEqual(node.status, TicketNodeStatus.FINISHED)
        self.assertEqual(node.process_result["status"]["state"], SOPSTaskStatus.FINISHED.value)
        self.assertEqual(node.sync_method, "direct")
        self.assertEqual(node.process_result["last_retry_at"], start.timestamp() + 0.5)
        rows = summary(self.strategy.strategy_id, start.date(), start.date())
        self.assertEqual({row["stage"]: row["p95"] for row in rows if row["count"]}, {"execution": 10, "sync": 2})
        mock_process.assert_called_once_with(risk_id=risk.risk_id, trigger_node_id=str(node.id))

    def test_retry_post_query_does_not_overwrite_callback_success(self):
        risk = self._create_risk(RiskStatus.AUTO_PROCESS, "retry-post-query-success")
        node = self._create_node(risk, "AutoProcess", callback_token="retry-token", last_synced_at=timezone.now())
        failed_status = {
            "state": SOPSTaskStatus.FAILED.value,
            "children": {"node1": {"id": "node1", "state": SOPSTaskStatus.FAILED.value}},
        }
        node.process_result = {"task": {"task_id": "task-retry"}, "status": failed_status}
        node.save(update_fields=["process_result"])
        calls = {"count": 0}

        def get_task_status(**kwargs):
            calls["count"] += 1
            if calls["count"] == 1:
                return dict(failed_status)
            current = TicketNode.objects.get(id=node.id)
            pr = dict(current.process_result or {})
            pr["status"] = {"state": SOPSTaskStatus.FINISHED.value}
            TicketNode.objects.filter(id=node.id).update(
                status=TicketNodeStatus.FINISHED,
                process_result=pr,
            )
            return dict(failed_status)

        with (
            mock.patch(
                "services.web.risk.resources.risk.api.bk_sops.get_task_status",
                side_effect=get_task_status,
            ),
            mock.patch(
                "services.web.risk.resources.risk.api.bk_sops.get_node_data",
                mock.Mock(return_value={"inputs": {}}),
            ),
            mock.patch("services.web.risk.resources.risk.api.bk_sops.operate_node"),
            mock.patch("services.web.risk.resources.risk.sync_auto_result.apply_async"),
            mock.patch("services.web.risk.resources.risk.get_request_username", return_value="tester"),
        ):
            resource.risk.retry_auto_process.perform_request({"risk_id": risk.risk_id, "node_id": node.id})

        node.refresh_from_db()
        self.assertEqual(node.status, TicketNodeStatus.FINISHED)
        self.assertEqual(node.process_result["status"]["state"], SOPSTaskStatus.FINISHED.value)

    def test_retry_post_query_old_failure_keeps_running_for_success_callback(self):
        risk = self._create_risk(RiskStatus.AUTO_PROCESS, "retry-post-query-failed")
        node = self._create_node(risk, "AutoProcess", callback_token="retry-token2", last_synced_at=timezone.now())
        running_with_failed_child = {
            "state": SOPSTaskStatus.RUNNING.value,
            "children": {"node1": {"id": "node1", "state": SOPSTaskStatus.FAILED.value}},
        }
        failed_status = {
            "state": SOPSTaskStatus.FAILED.value,
            "children": {"node1": {"id": "node1", "state": SOPSTaskStatus.FAILED.value}},
        }
        node.process_result = {"task": {"task_id": "task-retry2"}, "status": running_with_failed_child}
        node.save(update_fields=["process_result"])
        retry_finished_at = []

        def operate_node(**kwargs):
            time.sleep(0.01)
            retry_finished_at.append(time.time())

        with (
            mock.patch(
                "services.web.risk.resources.risk.api.bk_sops.get_task_status",
                side_effect=[dict(running_with_failed_child), dict(failed_status)],
            ),
            mock.patch(
                "services.web.risk.resources.risk.api.bk_sops.get_node_data",
                mock.Mock(return_value={"inputs": {}}),
            ),
            mock.patch(
                "services.web.risk.resources.risk.api.bk_sops.operate_node",
                side_effect=operate_node,
            ),
            mock.patch("services.web.risk.resources.risk.sync_auto_result.apply_async"),
            mock.patch("services.web.risk.resources.risk.get_request_username", return_value="tester"),
        ):
            resource.risk.retry_auto_process.perform_request({"risk_id": risk.risk_id, "node_id": node.id})

        node.refresh_from_db()
        self.assertEqual(node.status, TicketNodeStatus.RUNNING)
        self.assertGreaterEqual(node.process_result["last_retry_at"], retry_finished_at[-1])
        self.assertEqual(node.process_result["status"]["state"], SOPSTaskStatus.RUNNING.value)
        execution_round = node.process_result["execution_round"]
        with (
            mock.patch("services.web.risk.tasks._schedule_callback_detail_refresh"),
            mock.patch("services.web.risk.tasks.process_one_risk.delay") as mock_process,
        ):
            apply_sops_task_callback(str(node.id), callback_success=True, execution_round=execution_round)
        node.refresh_from_db()
        self.assertEqual(node.status, TicketNodeStatus.FINISHED)
        self.assertEqual(node.process_result["status"]["state"], SOPSTaskStatus.FINISHED.value)
        mock_process.assert_called_once_with(risk_id=risk.risk_id, trigger_node_id=str(node.id))

    def test_retry_rejected_defers_confirmation_until_node_finished(self):
        risk = self._create_risk(RiskStatus.AUTO_PROCESS, "retry-finished")
        node = self._create_node(
            risk, "AutoProcess", process_result={"task": {"task_id": "task-finished"}, "status": {"state": "RUNNING"}}
        )
        now = timezone.now()
        status = {"state": "FINISHED", "finish_time": (now - datetime.timedelta(seconds=5)).isoformat()}
        with (
            mock.patch("services.web.risk.resources.risk.api.bk_sops.get_task_status", return_value=status),
            mock.patch("services.web.risk.tasks.process_one_risk.delay"),
            mock.patch("django.utils.timezone.now", return_value=now) as clock,
        ):
            with self.assertRaises(RiskStatusInvalid):
                resource.risk.retry_auto_process.perform_request({"risk_id": risk.risk_id, "node_id": node.id})
            node.refresh_from_db()
            self.assertEqual(node.status, TicketNodeStatus.RUNNING)
            self.assertIsNone(node.first_confirmed_at)
            clock.return_value += datetime.timedelta(seconds=10)
            sync_one_auto_result(str(node.id))
        node.refresh_from_db()
        self.assertEqual(
            (node.status, node.first_confirmed_at, node.sync_method),
            (TicketNodeStatus.FINISHED, clock.return_value, "poll"),
        )

    def test_retry_rejected_does_not_overwrite_concurrent_callback_success(self):
        risk = self._create_risk(RiskStatus.AUTO_PROCESS, "retry-reject-concurrent-success")
        node = self._create_node(risk, "AutoProcess", callback_token="retry-reject-token")
        node.process_result = {
            "task": {"task_id": "task-retry-reject"},
            "status": {"state": SOPSTaskStatus.FAILED.value},
        }
        node.save(update_fields=["process_result"])

        def get_task_status(**kwargs):
            current = TicketNode.objects.get(id=node.id)
            process_result = dict(current.process_result or {})
            process_result["status"] = {"state": SOPSTaskStatus.FINISHED.value}
            TicketNode.objects.filter(id=node.id).update(
                status=TicketNodeStatus.FINISHED,
                process_result=process_result,
            )
            return {"state": SOPSTaskStatus.RUNNING.value, "children": {}}

        with mock.patch(
            "services.web.risk.resources.risk.api.bk_sops.get_task_status",
            side_effect=get_task_status,
        ):
            with self.assertRaises(RiskStatusInvalid):
                resource.risk.retry_auto_process.perform_request({"risk_id": risk.risk_id, "node_id": node.id})
        node.refresh_from_db()
        self.assertEqual(node.status, TicketNodeStatus.FINISHED)
        self.assertEqual(node.process_result["status"]["state"], SOPSTaskStatus.FINISHED.value)

    def test_first_round_failed_callback_can_refine_to_revoked(self):
        risk = self._create_risk(RiskStatus.AUTO_PROCESS, "first-round-revoked")
        node = self._create_node(risk, "AutoProcess", callback_token="revoked-token")
        node.process_result = {
            "task": {"task_id": "task-revoked"},
            "status": {"state": SOPSTaskStatus.RUNNING.value},
            "execution_round": 1,
        }
        node.save(update_fields=["process_result"])
        with (
            mock.patch("services.web.risk.tasks._schedule_callback_detail_refresh"),
            mock.patch("services.web.risk.tasks.process_one_risk.delay"),
        ):
            apply_sops_task_callback(str(node.id), callback_success=False, execution_round=1)
        node.refresh_from_db()
        self.assertEqual(node.process_result["status"]["state"], SOPSTaskStatus.FAILED.value)
        with mock.patch(
            "services.web.risk.tasks.api.bk_sops.get_task_status",
            mock.Mock(return_value={"state": SOPSTaskStatus.REVOKED.value}),
        ):
            refresh_auto_process_detail(str(node.id), retry=0)
        node.refresh_from_db()
        self.assertEqual(node.status, TicketNodeStatus.FINISHED)
        self.assertEqual(node.process_result["status"]["state"], SOPSTaskStatus.REVOKED.value)

    def test_process_one_risk_requeues_on_lock_contention(self):
        risk = self._create_risk(RiskStatus.AUTO_PROCESS, "lock-risk")
        cache = CursorCache()
        cache.set(f"celery:process_one_risk:{risk.risk_id}", "other-owner", timeout=60)
        with (
            mock.patch("services.web.risk.tasks.cache", cache),
            mock.patch("core.lock.cache", cache),
            mock.patch.object(process_one_risk, "apply_async") as mock_retry,
        ):
            process_one_risk(risk_id=risk.risk_id)

        mock_retry.assert_called_once()
        self.assertEqual(mock_retry.call_args.kwargs["kwargs"]["risk_id"], risk.risk_id)
        self.assertEqual(mock_retry.call_args.kwargs["countdown"], 30)

    def test_long_term_sync_failure_closes_old_risk_and_finishes_node(self):
        risk = self._create_risk(RiskStatus.AUTO_PROCESS, "long-term-risk")
        old_dt = timezone.now() - datetime.timedelta(days=400)
        Risk.objects.filter(pk=risk.pk).update(created_at=old_dt)
        node = self._create_node(
            risk,
            "AutoProcess",
            callback_token="",
            timestamp=old_dt.timestamp(),
        )
        node.process_result = {"task": {"task_id": "old-task"}, "status": {"state": "RUNNING"}}
        node.save(update_fields=["process_result"])

        cache = CursorCache()
        with (
            mock.patch("services.web.risk.tasks.cache", cache),
            mock.patch(
                "services.web.risk.tasks.api.bk_sops.get_task_status",
                side_effect=RuntimeError(LONG_TERM_DATA_ERROR),
            ),
            mock.patch("services.web.risk.tasks.api.bk_sops.operate_task") as mock_revoke,
            mock.patch("services.web.risk.tasks.CloseRisk") as mock_close,
        ):
            for _ in range(settings.PROCESS_RISK_MAX_RETRY):
                sync_one_auto_result(str(node.id))

        mock_revoke.assert_called_once()
        self.assertEqual(mock_revoke.call_args.kwargs["task_id"], "old-task")
        mock_close.assert_called_once()
        self.assertEqual(mock_close.call_args.kwargs["risk_id"], risk.risk_id)
        node.refresh_from_db()
        self.assertEqual(node.status, TicketNodeStatus.FINISHED)
        self.assertEqual(node.process_result["status"]["state"], "REVOKED")
        self.assertIsNotNone(node.last_synced_at)

    def test_long_term_cleanup_gives_up_after_three_failures_without_transfer(self):
        risk = self._create_risk(RiskStatus.AUTO_PROCESS, "long-term-revoke-fail")
        old_dt = timezone.now() - datetime.timedelta(days=400)
        Risk.objects.filter(pk=risk.pk).update(created_at=old_dt)
        node = self._create_node(
            risk,
            "AutoProcess",
            callback_token="",
            timestamp=old_dt.timestamp(),
        )
        node.process_result = {"task": {"task_id": "old-task"}, "status": {"state": "RUNNING"}}
        node.save(update_fields=["process_result"])

        cache = CursorCache()
        with (
            mock.patch("services.web.risk.tasks.cache", cache),
            mock.patch(
                "services.web.risk.tasks.api.bk_sops.get_task_status",
                side_effect=RuntimeError(LONG_TERM_DATA_ERROR),
            ),
            mock.patch(
                "services.web.risk.tasks.api.bk_sops.operate_task",
                side_effect=RuntimeError("revoke failed"),
            ) as mock_revoke,
            mock.patch("services.web.risk.tasks.CloseRisk") as mock_close,
            mock.patch("services.web.risk.tasks.TransOperator") as mock_transfer,
        ):
            for _ in range(settings.PROCESS_RISK_MAX_RETRY + 2):
                sync_one_auto_result(str(node.id))
            sync_one_auto_result(str(node.id))

        mock_revoke.assert_called()
        self.assertEqual(mock_revoke.call_count, 3)
        mock_close.assert_not_called()
        mock_transfer.assert_not_called()
        risk.refresh_from_db()
        self.assertEqual(risk.status, RiskStatus.AUTO_PROCESS)
        node.refresh_from_db()
        self.assertEqual(node.status, TicketNodeStatus.RUNNING)
        self.assertIn(f"risk:long_term_cleanup_giveup:{risk.risk_id}", cache.store)

    def test_long_term_sync_failure_closes_when_task_already_terminal_before_revoke(self):
        risk = self._create_risk(RiskStatus.AUTO_PROCESS, "long-term-terminal")
        old_dt = timezone.now() - datetime.timedelta(days=400)
        Risk.objects.filter(pk=risk.pk).update(created_at=old_dt)
        node = self._create_node(
            risk,
            "AutoProcess",
            callback_token="",
            timestamp=old_dt.timestamp(),
        )
        node.process_result = {"task": {"task_id": "old-task"}, "status": {"state": "RUNNING"}}
        node.save(update_fields=["process_result"])

        cache = CursorCache()
        with (
            mock.patch("services.web.risk.tasks.cache", cache),
            mock.patch(
                "services.web.risk.tasks.api.bk_sops.get_task_status",
                side_effect=[
                    RuntimeError(LONG_TERM_DATA_ERROR),
                    RuntimeError(LONG_TERM_DATA_ERROR),
                    RuntimeError(LONG_TERM_DATA_ERROR),
                    {"state": "FINISHED"},
                ],
            ),
            mock.patch("services.web.risk.tasks.api.bk_sops.operate_task") as mock_revoke,
            mock.patch("services.web.risk.tasks.CloseRisk") as mock_close,
            mock.patch("services.web.risk.tasks.TransOperator") as mock_transfer,
        ):
            for _ in range(settings.PROCESS_RISK_MAX_RETRY):
                sync_one_auto_result(str(node.id))

        mock_revoke.assert_not_called()
        mock_transfer.assert_not_called()
        mock_close.assert_called_once()
        node.refresh_from_db()
        self.assertEqual(node.status, TicketNodeStatus.FINISHED)
        self.assertEqual(node.process_result["status"]["state"], "FINISHED")

    def test_long_term_cleanup_skips_newer_task(self):
        risk = self._create_risk(RiskStatus.AUTO_PROCESS, "long-term-newer-task")
        old_dt = timezone.now() - datetime.timedelta(days=400)
        Risk.objects.filter(pk=risk.pk).update(created_at=old_dt)
        old_node = self._create_node(
            risk,
            "AutoProcess",
            callback_token="",
            timestamp=old_dt.timestamp(),
        )
        old_node.process_result = {"task": {"task_id": "old-task"}, "status": {"state": "RUNNING"}}
        old_node.save(update_fields=["process_result"])
        new_node = self._create_node(
            risk,
            "AutoProcess",
            callback_token="new-token",
            timestamp=timezone.now().timestamp(),
        )
        new_node.process_result = {"task": {"task_id": "new-task"}, "status": {"state": "RUNNING"}}
        new_node.save(update_fields=["process_result"])

        cache = CursorCache()
        with (
            mock.patch("services.web.risk.tasks.cache", cache),
            mock.patch(
                "services.web.risk.tasks.api.bk_sops.get_task_status",
                side_effect=RuntimeError(LONG_TERM_DATA_ERROR),
            ),
            mock.patch("services.web.risk.tasks.api.bk_sops.operate_task") as mock_revoke,
            mock.patch("services.web.risk.tasks.CloseRisk") as mock_close,
        ):
            for _ in range(settings.PROCESS_RISK_MAX_RETRY):
                sync_one_auto_result(str(old_node.id))

        mock_revoke.assert_not_called()
        mock_close.assert_not_called()
        old_node.refresh_from_db()
        new_node.refresh_from_db()
        self.assertEqual(old_node.status, TicketNodeStatus.RUNNING)
        self.assertEqual(new_node.status, TicketNodeStatus.RUNNING)

    def test_close_failure_rolls_back_finished_node(self):
        risk = self._create_risk(RiskStatus.AUTO_PROCESS, "long-term-close-rollback")
        old_dt = timezone.now() - datetime.timedelta(days=400)
        Risk.objects.filter(pk=risk.pk).update(created_at=old_dt)
        node = self._create_node(
            risk,
            "AutoProcess",
            callback_token="",
            timestamp=old_dt.timestamp(),
        )
        node.process_result = {"task": {"task_id": "old-task"}, "status": {"state": "RUNNING"}}
        node.save(update_fields=["process_result"])

        cache = CursorCache()
        close_run = mock.Mock(side_effect=RuntimeError("close failed"))
        with (
            mock.patch("services.web.risk.tasks.cache", cache),
            mock.patch(
                "services.web.risk.tasks.api.bk_sops.get_task_status",
                side_effect=RuntimeError(LONG_TERM_DATA_ERROR),
            ),
            mock.patch("services.web.risk.tasks.api.bk_sops.operate_task") as mock_revoke,
            mock.patch(
                "services.web.risk.tasks.CloseRisk",
                mock.Mock(return_value=mock.Mock(run=close_run)),
            ),
        ):
            for _ in range(settings.PROCESS_RISK_MAX_RETRY):
                sync_one_auto_result(str(node.id))
            # 关单失败回滚后，下一次重试应跳过撤销，直接重试关单。
            sync_one_auto_result(str(node.id))

        mock_revoke.assert_called_once()
        self.assertEqual(close_run.call_count, 2)
        risk.refresh_from_db()
        node.refresh_from_db()
        self.assertEqual(risk.status, RiskStatus.AUTO_PROCESS)
        self.assertEqual(node.status, TicketNodeStatus.RUNNING)

    def test_long_term_cleanup_skips_manually_retried_old_node(self):
        risk = self._create_risk(RiskStatus.AUTO_PROCESS, "long-term-retried")
        old_dt = timezone.now() - datetime.timedelta(days=400)
        Risk.objects.filter(pk=risk.pk).update(created_at=old_dt)
        node = self._create_node(
            risk,
            "AutoProcess",
            callback_token="",
            timestamp=old_dt.timestamp(),
        )
        node.process_result = {
            "task": {"task_id": "old-task"},
            "status": {"state": "RUNNING"},
            "execution_round": 2,
            "last_retry_at": timezone.now().timestamp(),
        }
        node.save(update_fields=["process_result"])

        cache = CursorCache()
        with (
            mock.patch("services.web.risk.tasks.cache", cache),
            mock.patch(
                "services.web.risk.tasks.api.bk_sops.get_task_status",
                side_effect=RuntimeError(LONG_TERM_DATA_ERROR),
            ),
            mock.patch("services.web.risk.tasks.api.bk_sops.operate_task") as mock_revoke,
            mock.patch("services.web.risk.tasks.CloseRisk") as mock_close,
        ):
            for _ in range(settings.PROCESS_RISK_MAX_RETRY):
                sync_one_auto_result(str(node.id))

        mock_revoke.assert_not_called()
        mock_close.assert_not_called()
        node.refresh_from_db()
        self.assertEqual(node.status, TicketNodeStatus.RUNNING)

    def test_task_not_found_closes_without_revoke(self):
        risk = self._create_risk(RiskStatus.AUTO_PROCESS, "long-term-not-found")
        old_dt = timezone.now() - datetime.timedelta(days=400)
        Risk.objects.filter(pk=risk.pk).update(created_at=old_dt)
        node = self._create_node(
            risk,
            "AutoProcess",
            callback_token="",
            timestamp=old_dt.timestamp(),
        )
        node.process_result = {"task": {"task_id": "old-task"}, "status": {"state": "RUNNING"}}
        node.save(update_fields=["process_result"])

        cache = CursorCache()
        with (
            mock.patch("services.web.risk.tasks.cache", cache),
            mock.patch(
                "services.web.risk.tasks.api.bk_sops.get_task_status",
                side_effect=RuntimeError(
                    "数据不存在错误: 数据不存在错误, 错误内容 TaskFlowInstance(id=1089311) does not exist. | process_exception"
                ),
            ),
            mock.patch("services.web.risk.tasks.api.bk_sops.operate_task") as mock_revoke,
            mock.patch("services.web.risk.tasks.CloseRisk") as mock_close,
        ):
            for _ in range(settings.PROCESS_RISK_MAX_RETRY):
                sync_one_auto_result(str(node.id))

        mock_revoke.assert_not_called()
        mock_close.assert_called_once()
        node.refresh_from_db()
        self.assertEqual(node.status, TicketNodeStatus.FINISHED)
        self.assertEqual(node.process_result["status"]["state"], "EXPIRED")

    def test_transient_and_local_errors_do_not_trigger_long_term_cleanup(self):
        risk = self._create_risk(RiskStatus.AUTO_PROCESS, "long-term-transient")
        old_dt = timezone.now() - datetime.timedelta(days=400)
        Risk.objects.filter(pk=risk.pk).update(created_at=old_dt)
        node = self._create_node(
            risk,
            "AutoProcess",
            callback_token="",
            timestamp=old_dt.timestamp(),
        )
        node.process_result = {"task": {"task_id": "old-task"}, "status": {"state": "RUNNING"}}
        node.save(update_fields=["process_result"])

        cache = CursorCache()
        with (
            mock.patch("services.web.risk.tasks.cache", cache),
            mock.patch(
                "services.web.risk.tasks.api.bk_sops.get_task_status",
                side_effect=[
                    RuntimeError("API rate limit exceeded by resource strategy"),
                    RuntimeError("The server did not send any data in the allotted time."),
                    RuntimeError("[1650200] Bad Gateway [upstream_error=\"cannot read header from upstream.\"]"),
                    RuntimeError("local parse error"),
                ],
            ),
            mock.patch("services.web.risk.tasks.api.bk_sops.operate_task") as mock_revoke,
            mock.patch("services.web.risk.tasks.CloseRisk") as mock_close,
        ):
            for _ in range(settings.PROCESS_RISK_MAX_RETRY):
                sync_one_auto_result(str(node.id))

        mock_revoke.assert_not_called()
        mock_close.assert_not_called()
        node.refresh_from_db()
        self.assertEqual(node.status, TicketNodeStatus.RUNNING)

    def test_long_term_sync_failure_continues_revoke_when_node_missing_task_id(self):
        risk = self._create_risk(RiskStatus.AUTO_PROCESS, "long-term-missing-task")
        old_dt = timezone.now() - datetime.timedelta(days=400)
        Risk.objects.filter(pk=risk.pk).update(created_at=old_dt)
        missing_node = self._create_node(
            risk,
            "AutoProcess",
            callback_token="",
            timestamp=old_dt.timestamp(),
        )
        missing_node.process_result = {"status": {"state": "RUNNING"}}
        missing_node.save(update_fields=["process_result"])
        valid_node = self._create_node(
            risk,
            "AutoProcess",
            callback_token="",
            timestamp=old_dt.timestamp() - 1,
        )
        valid_node.process_result = {"task": {"task_id": "valid-task"}, "status": {"state": "RUNNING"}}
        valid_node.save(update_fields=["process_result"])

        cache = CursorCache()
        cache.set(f"risk:sync_one_fail:{missing_node.id}", settings.PROCESS_RISK_MAX_RETRY - 1)
        with (
            mock.patch("services.web.risk.tasks.cache", cache),
            mock.patch(
                "services.web.risk.tasks.api.bk_sops.get_task_status",
                side_effect=RuntimeError(LONG_TERM_DATA_ERROR),
            ),
            mock.patch("services.web.risk.tasks.api.bk_sops.operate_task") as mock_revoke,
            mock.patch("services.web.risk.tasks.CloseRisk") as mock_close,
        ):
            from services.web.risk.tasks import _handle_sync_one_failure

            _handle_sync_one_failure(str(missing_node.id))

        mock_revoke.assert_called_once()
        self.assertEqual(mock_revoke.call_args.kwargs["task_id"], "valid-task")
        mock_close.assert_called_once()
        missing_node.refresh_from_db()
        valid_node.refresh_from_db()
        self.assertEqual(missing_node.status, TicketNodeStatus.FINISHED)
        self.assertEqual(missing_node.process_result["status"]["state"], "EXPIRED")
        self.assertEqual(valid_node.status, TicketNodeStatus.FINISHED)
        self.assertEqual(valid_node.process_result["status"]["state"], "REVOKED")

    def test_long_term_sync_failure_still_closes_when_callback_finishes_node_during_revoke(self):
        risk = self._create_risk(RiskStatus.AUTO_PROCESS, "long-term-revoke-race")
        old_dt = timezone.now() - datetime.timedelta(days=400)
        Risk.objects.filter(pk=risk.pk).update(created_at=old_dt)
        node = self._create_node(
            risk,
            "AutoProcess",
            callback_token="",
            timestamp=old_dt.timestamp(),
        )
        node.process_result = {"task": {"task_id": "old-task"}, "status": {"state": "RUNNING"}}
        node.save(update_fields=["process_result"])

        def finish_node_during_revoke(*args, **kwargs):
            TicketNode.objects.filter(id=node.id).update(status=TicketNodeStatus.FINISHED)

        cache = CursorCache()
        with (
            mock.patch("services.web.risk.tasks.cache", cache),
            mock.patch(
                "services.web.risk.tasks.api.bk_sops.get_task_status",
                side_effect=RuntimeError(LONG_TERM_DATA_ERROR),
            ),
            mock.patch(
                "services.web.risk.tasks.api.bk_sops.operate_task",
                side_effect=finish_node_during_revoke,
            ),
            mock.patch("services.web.risk.tasks.CloseRisk") as mock_close,
        ):
            for _ in range(settings.PROCESS_RISK_MAX_RETRY):
                sync_one_auto_result(str(node.id))

        mock_close.assert_called_once()
        node.refresh_from_db()
        self.assertEqual(node.status, TicketNodeStatus.FINISHED)

    def test_sync_keeps_terminal_against_stale_running(self):
        risk = self._create_risk(RiskStatus.AUTO_PROCESS, "sync-terminal")
        node = self._create_node(risk, "AutoProcess", callback_token="token")
        node.process_result = {"task": {"task_id": "task-1"}, "status": {"state": "FINISHED"}}
        node.status = TicketNodeStatus.FINISHED
        node.save(update_fields=["process_result", "status"])

        with (
            mock.patch(
                "services.web.risk.tasks.api.bk_sops.get_task_status",
                mock.Mock(return_value={"state": "RUNNING"}),
            ),
            mock.patch("services.web.risk.tasks.process_one_risk.delay") as mock_process,
        ):
            sync_one_auto_result(str(node.id))

        node.refresh_from_db()
        self.assertEqual(node.status, TicketNodeStatus.FINISHED)
        self.assertEqual(node.process_result["status"]["state"], "FINISHED")
        mock_process.assert_called_once_with(risk_id=risk.risk_id, trigger_node_id=str(node.id))
