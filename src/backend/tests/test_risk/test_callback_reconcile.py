# -*- coding: utf-8 -*-
"""回调接入后的周期兜底候选与回调幂等测试。"""

import datetime
from typing import Optional
from unittest import mock

from django.conf import settings
from django.utils import timezone

from services.web.risk.constants import RiskStatus, TicketNodeStatus
from services.web.risk.models import Risk, TicketNode
from services.web.risk.tasks import (
    _build_process_risk_candidates,
    apply_sops_task_callback,
    process_one_risk,
    sync_auto_result,
    sync_one_auto_result,
)
from services.web.strategy_v2.models import Strategy
from tests.base import TestCase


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
        status: str = TicketNodeStatus.RUNNING,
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
            process_result={},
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

        candidate_ids = set(_build_process_risk_candidates().values_list("risk_id", flat=True))
        self.assertEqual(
            candidate_ids,
            {
                new_risk.risk_id,
                approve_finished.risk_id,
                approve_missing.risk_id,
                auto_finished.risk_id,
            },
        )
        self.assertNotIn(approve_fresh.risk_id, candidate_ids)
        self.assertNotIn(approve_stale.risk_id, candidate_ids)
        self.assertNotIn(auto_fresh.risk_id, candidate_ids)
        self.assertNotIn(auto_legacy_running.risk_id, candidate_ids)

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
        mock_process.assert_called_once_with(risk_id=risk.risk_id)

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
                side_effect=RuntimeError("gateway timeout"),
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

    def test_long_term_sync_failure_transfers_to_operator_when_revoke_failed(self):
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
                side_effect=RuntimeError("gateway timeout"),
            ),
            mock.patch(
                "services.web.risk.tasks.api.bk_sops.operate_task",
                side_effect=RuntimeError("revoke failed"),
            ),
            mock.patch("services.web.risk.tasks.CloseRisk") as mock_close,
            mock.patch(
                "services.web.risk.tasks.TransOperator.load_security_person",
                return_value=["security-person"],
            ),
            mock.patch("services.web.risk.handlers.ticket.RiskFlowBaseHandler.auth_current_operator"),
            mock.patch("services.web.risk.handlers.ticket.RiskFlowBaseHandler.notice_current_operator"),
            mock.patch("services.web.risk.handlers.ticket.RiskFlowBaseHandler.auth_notice_user"),
        ):
            for _ in range(settings.PROCESS_RISK_MAX_RETRY):
                sync_one_auto_result(str(node.id))

        mock_close.assert_not_called()
        risk.refresh_from_db()
        self.assertEqual(risk.status, RiskStatus.AWAIT_PROCESS)
        self.assertEqual(risk.current_operator, ["security-person"])
        node.refresh_from_db()
        self.assertEqual(node.status, TicketNodeStatus.FINISHED)
        self.assertIn("已转人工处理", node.process_result["failure_hint"])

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
                    RuntimeError("gateway timeout"),
                    RuntimeError("gateway timeout"),
                    RuntimeError("gateway timeout"),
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

    def test_transfer_to_manual_rolls_back_when_finishing_nodes_failed(self):
        risk = self._create_risk(RiskStatus.AUTO_PROCESS, "long-term-transfer-atomic")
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
                side_effect=RuntimeError("gateway timeout"),
            ),
            mock.patch(
                "services.web.risk.tasks.api.bk_sops.operate_task",
                side_effect=RuntimeError("revoke failed"),
            ),
            mock.patch(
                "services.web.risk.tasks.TicketNode.objects.bulk_update",
                side_effect=RuntimeError("bulk update failed"),
            ),
            mock.patch(
                "services.web.risk.tasks.TransOperator.load_security_person",
                return_value=["security-person"],
            ),
            mock.patch("services.web.risk.handlers.ticket.RiskFlowBaseHandler.auth_current_operator"),
            mock.patch("services.web.risk.handlers.ticket.RiskFlowBaseHandler.notice_current_operator"),
            mock.patch("services.web.risk.handlers.ticket.RiskFlowBaseHandler.auth_notice_user"),
        ):
            for _ in range(settings.PROCESS_RISK_MAX_RETRY):
                sync_one_auto_result(str(node.id))

        risk.refresh_from_db()
        node.refresh_from_db()
        self.assertEqual(risk.status, RiskStatus.AUTO_PROCESS)
        self.assertEqual(risk.current_operator, [])
        self.assertEqual(node.status, TicketNodeStatus.RUNNING)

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
                side_effect=RuntimeError("gateway timeout"),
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

    def test_long_term_sync_failure_skips_revoke_during_cooldown(self):
        risk = self._create_risk(RiskStatus.AUTO_PROCESS, "long-term-revoke-cooldown")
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
        cache.set(f"risk:sync_one_fail:{node.id}", settings.PROCESS_RISK_MAX_RETRY - 1)
        cache.set(f"risk:long_term_revoke_cooldown:{risk.risk_id}", 1)
        with (
            mock.patch("services.web.risk.tasks.cache", cache),
            mock.patch(
                "services.web.risk.tasks.api.bk_sops.get_task_status",
                side_effect=RuntimeError("gateway timeout"),
            ),
            mock.patch("services.web.risk.tasks.api.bk_sops.operate_task") as mock_revoke,
            mock.patch("services.web.risk.tasks.CloseRisk") as mock_close,
            mock.patch(
                "services.web.risk.tasks.TransOperator.load_security_person",
                return_value=["security-person"],
            ),
            mock.patch("services.web.risk.handlers.ticket.RiskFlowBaseHandler.auth_current_operator"),
            mock.patch("services.web.risk.handlers.ticket.RiskFlowBaseHandler.notice_current_operator"),
            mock.patch("services.web.risk.handlers.ticket.RiskFlowBaseHandler.auth_notice_user"),
        ):
            sync_one_auto_result(str(node.id))

        mock_revoke.assert_not_called()
        mock_close.assert_not_called()
        risk.refresh_from_db()
        self.assertEqual(risk.status, RiskStatus.AWAIT_PROCESS)
        self.assertEqual(risk.current_operator, ["security-person"])
        node.refresh_from_db()
        self.assertEqual(node.status, TicketNodeStatus.FINISHED)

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
                side_effect=RuntimeError("gateway timeout"),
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
                side_effect=RuntimeError("gateway timeout"),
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
        mock_process.assert_called_once_with(risk_id=risk.risk_id)
