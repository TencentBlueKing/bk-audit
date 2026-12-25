# -*- coding: utf-8 -*-
"""SOPS/ITSM 回调入口、异步分发与详情补全测试。"""

import datetime
from types import SimpleNamespace
from unittest import mock

from bk_resource import resource
from django.conf import settings
from django.utils import timezone
from rest_framework.test import APIRequestFactory

from services.web.risk.constants import RiskStatus, TicketNodeStatus
from services.web.risk.models import Risk, TicketNode
from services.web.risk.resources.risk import RiskApproveCallback
from services.web.risk.serializers import TicketNodeSerializer
from services.web.risk.tasks import refresh_auto_process_detail
from services.web.risk.utils import dispatch_node_sync, flush_pending_callback
from services.web.risk.views import SopsTaskCallbackView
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


class CallbackEntrypointTestBase(TestCase):
    def setUp(self):
        super().setUp()
        self.strategy = Strategy.objects.create(
            namespace=settings.DEFAULT_NAMESPACE,
            strategy_name="callback-entrypoint",
            is_formal=True,
        )

    def _create_risk(self, status: str, raw_event_id: str) -> Risk:
        return Risk.objects.create(
            strategy=self.strategy,
            raw_event_id=raw_event_id,
            event_time=datetime.datetime.now(),
            event_data={},
            event_type=[],
            status=status,
        )

    def _create_node(self, risk: Risk, action: str, **kwargs) -> TicketNode:
        defaults = {
            "risk_id": risk.risk_id,
            "operator": "admin",
            "action": action,
            "timestamp": timezone.now().timestamp(),
            "time": "2026-12-18 00:00:00",
            "process_result": {},
            "status": TicketNodeStatus.RUNNING,
        }
        defaults.update(kwargs)
        return TicketNode.objects.create(**defaults)


class DispatchNodeSyncTest(CallbackEntrypointTestBase):
    def _node(self, status=TicketNodeStatus.RUNNING):
        return SimpleNamespace(id="node-1", status=status)

    def test_sops_callback_success_routes_to_apply_task(self):
        cache = CursorCache()
        with (
            mock.patch("services.web.risk.utils.utils.cache", cache),
            mock.patch("services.web.risk.tasks.apply_sops_task_callback.apply_async") as mock_apply,
        ):
            result = dispatch_node_sync(self._node(), source="sops", task_success=True)

        self.assertEqual(result, {"result": True, "handled": True})
        self.assertEqual(
            mock_apply.call_args.kwargs["kwargs"],
            {
                "node_id": "node-1",
                "callback_success": True,
                "execution_round": 1,
            },
        )

    def test_itsm_callback_routes_to_sync_task(self):
        cache = CursorCache()
        with (
            mock.patch("services.web.risk.utils.utils.cache", cache),
            mock.patch("services.web.risk.tasks.sync_one_auto_result.apply_async") as mock_sync,
        ):
            result = dispatch_node_sync(self._node(), source="itsm")

        self.assertEqual(result, {"result": True, "handled": True})
        self.assertEqual(mock_sync.call_args.kwargs["kwargs"], {"node_id": "node-1", "source": "callback"})

    def test_finished_or_duplicate_callback_is_ignored(self):
        finished = self._node(status=TicketNodeStatus.FINISHED)
        with mock.patch("services.web.risk.utils.utils.cache.add") as mock_add:
            self.assertFalse(dispatch_node_sync(finished, source="sops", task_success=True)["handled"])
            mock_add.assert_not_called()

        cache = CursorCache()
        cache.set("risk:callback:dispatch:itsm:node-1:1:query", 1)
        with (
            mock.patch("services.web.risk.utils.utils.cache", cache),
            mock.patch("services.web.risk.tasks.sync_one_auto_result.apply_async") as mock_sync,
        ):
            self.assertFalse(dispatch_node_sync(self._node(), source="itsm")["handled"])
            mock_sync.assert_not_called()

    def test_sops_failure_then_success_not_deduplicated_together(self):
        cache = CursorCache()
        node = self._node()
        with (
            mock.patch("services.web.risk.utils.utils.cache", cache),
            mock.patch("services.web.risk.tasks.apply_sops_task_callback.apply_async") as mock_apply,
        ):
            self.assertTrue(dispatch_node_sync(node, source="sops", task_success=False)["handled"])
            self.assertTrue(dispatch_node_sync(node, source="sops", task_success=True)["handled"])
            self.assertFalse(dispatch_node_sync(node, source="sops", task_success=True)["handled"])

        self.assertEqual(mock_apply.call_count, 2)
        self.assertFalse(mock_apply.call_args_list[0].kwargs["kwargs"]["callback_success"])
        self.assertTrue(mock_apply.call_args_list[1].kwargs["kwargs"]["callback_success"])


class FlushPendingCallbackTest(CallbackEntrypointTestBase):
    def test_flush_consumes_retry_payload_and_passes_task_success(self):
        risk = self._create_risk(RiskStatus.AUTO_PROCESS, "flush-risk")
        TicketNode.objects.create(
            risk_id=risk.risk_id,
            operator="admin",
            action="AutoProcess",
            timestamp=timezone.now().timestamp(),
            time="2026-12-18 00:00:00",
            process_result={},
            status=TicketNodeStatus.RUNNING,
            callback_token="flush-token",
            sops_task_id="task-1",
        )
        cache = CursorCache()
        cache.set("risk:callback:retry:flush-token", {"task_id": "task-1", "task_success": True})
        cache.set("risk:callback:pending:flush-token", 1)
        with (
            mock.patch("services.web.risk.utils.utils.cache", cache),
            mock.patch(
                "services.web.risk.utils.utils.dispatch_node_sync",
                mock.Mock(return_value={"result": True, "handled": True}),
            ) as mock_dispatch,
        ):
            result = flush_pending_callback("flush-token", source="sops")

        self.assertEqual(result, {"result": True, "handled": True})
        self.assertEqual(mock_dispatch.call_args.kwargs["task_success"], True)
        self.assertNotIn("risk:callback:retry:flush-token", cache.store)
        self.assertNotIn("risk:callback:pending:flush-token", cache.store)

    def test_flush_without_payload_keeps_pending(self):
        cache = CursorCache()
        cache.set("risk:callback:pending:no-payload", 1)
        with mock.patch("services.web.risk.utils.utils.cache", cache):
            self.assertIsNone(flush_pending_callback("no-payload", source="sops"))
        self.assertIn("risk:callback:pending:no-payload", cache.store)

    def test_flush_mismatch_logs_truncated_token(self):
        risk = self._create_risk(RiskStatus.AUTO_PROCESS, "flush-log-risk")
        full_token = "abcdef0123456789abcdef0123456789"
        TicketNode.objects.create(
            risk_id=risk.risk_id,
            operator="admin",
            action="AutoProcess",
            timestamp=timezone.now().timestamp(),
            time="2026-12-18 00:00:00",
            process_result={},
            status=TicketNodeStatus.RUNNING,
            callback_token=full_token,
            sops_task_id="node-task",
        )
        cache = CursorCache()
        cache.set(
            f"risk:callback:retry:{full_token}",
            {"task_id": "wrong-task", "task_success": True},
        )
        with (
            mock.patch("services.web.risk.utils.utils.cache", cache),
            self.assertLogs("celery", level="WARNING") as captured,
        ):
            result = flush_pending_callback(full_token, source="sops")

        self.assertFalse(result["handled"])
        output = "\n".join(captured.output)
        self.assertIn(full_token[:8], output)
        self.assertNotIn(full_token, output)


class TicketNodeSerializerTest(CallbackEntrypointTestBase):
    def test_callback_token_and_last_synced_at_are_not_exposed(self):
        risk = self._create_risk(RiskStatus.AUTO_PROCESS, "serializer-risk")
        node = self._create_node(
            risk,
            "AutoProcess",
            callback_token="secret-callback-token",
            sops_task_id="task-1",
            last_synced_at=timezone.now(),
        )
        data = TicketNodeSerializer(node).data
        self.assertNotIn("callback_token", data)
        self.assertNotIn("last_synced_at", data)
        self.assertEqual(data["sops_task_id"], "task-1")


class SopsTaskCallbackViewTest(CallbackEntrypointTestBase):
    def setUp(self):
        super().setUp()
        self.factory = APIRequestFactory()

    def _post(self, token, payload):
        request = self.factory.post(f"/api/v1/risk/sops_task_callback/{token}/", payload, format="json")
        return SopsTaskCallbackView.as_view()(request, token=token)

    def test_callback_dispatches_known_node(self):
        risk = self._create_risk(RiskStatus.AUTO_PROCESS, "view-risk")
        node = self._create_node(
            risk,
            "AutoProcess",
            callback_token="view-token",
            sops_task_id="2280146",
            last_synced_at=timezone.now(),
        )
        cache = CursorCache()
        with (
            mock.patch("services.web.risk.utils.utils.cache", cache),
            mock.patch("services.web.risk.tasks.apply_sops_task_callback.apply_async") as mock_apply,
        ):
            response = self._post("view-token", {"task_id": 2280146, "task_success": True})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data, {"result": True, "handled": True})
        self.assertEqual(
            mock_apply.call_args.kwargs["kwargs"],
            {"node_id": str(node.id), "callback_success": True, "execution_round": 1},
        )

    def test_unknown_token_returns_handled_false(self):
        response = self._post("missing-token", {"task_id": 1, "task_success": True})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data, {"result": True, "handled": False})

    def test_pending_callback_stores_retry_payload(self):
        with (
            mock.patch("services.web.risk.views.is_callback_pending", return_value=True),
            mock.patch("services.web.risk.views.store_callback_retry") as mock_store,
        ):
            response = self._post("pending-token", {"task_id": 123, "task_success": False})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data, {"result": True, "handled": False})
        mock_store.assert_called_once_with("pending-token", {"task_id": "123", "task_success": False})


class RiskApproveCallbackTest(CallbackEntrypointTestBase):
    def test_callback_matches_ticket_and_dispatches(self):
        risk = self._create_risk(RiskStatus.FOR_APPROVE, "itsm-risk")
        node = self._create_node(
            risk,
            "ForApprove",
            itsm_ticket_id="ticket-1",
            callback_token="itsm-token",
        )
        with mock.patch(
            "services.web.risk.resources.risk.dispatch_node_sync",
            mock.Mock(return_value={"result": True, "handled": True}),
        ) as mock_dispatch:
            result = RiskApproveCallback().perform_request(
                {"callback_token": "itsm-token", "ticket": {"id": "ticket-1"}}
            )

        self.assertEqual(result, {"result": True, "message": "success"})
        mock_dispatch.assert_called_once_with(node, source="itsm")

    def test_callback_token_mismatch_rejects(self):
        risk = self._create_risk(RiskStatus.FOR_APPROVE, "itsm-bad-token")
        self._create_node(
            risk,
            "ForApprove",
            itsm_ticket_id="ticket-2",
            callback_token="stored-token",
        )
        with mock.patch("services.web.risk.resources.risk.dispatch_node_sync") as mock_dispatch:
            result = RiskApproveCallback().perform_request(
                {"callback_token": "wrong-token", "ticket": {"id": "ticket-2"}}
            )

        self.assertEqual(result, {"result": False, "message": "invalid callback"})
        mock_dispatch.assert_not_called()


class RefreshAutoProcessDetailTest(CallbackEntrypointTestBase):
    def test_terminal_status_fills_detail_fields(self):
        risk = self._create_risk(RiskStatus.AUTO_PROCESS, "detail-risk")
        node = self._create_node(
            risk,
            "AutoProcess",
            status=TicketNodeStatus.FINISHED,
            callback_token="detail-token",
            sops_task_id="task-1",
        )
        node.process_result = {
            "task": {"task_id": "task-1"},
            "status": {"state": "FINISHED"},
            "failure_hint": "old failure",
        }
        completed = timezone.now()
        node.local_finished_at = completed
        node.sync_source = "callback"
        node.terminal_reason = "terminal"
        node.save(update_fields=["process_result", "local_finished_at", "sync_source", "terminal_reason"])
        status = {
            "state": "FINISHED",
            "start_time": "2026-12-21 10:00:00 +0800",
            "finish_time": "2026-12-21 10:01:00 +0800",
        }
        with mock.patch(
            "services.web.risk.tasks.api.bk_sops.get_task_status",
            mock.Mock(return_value=status),
        ):
            refresh_auto_process_detail(str(node.id))

        node.refresh_from_db()
        self.assertEqual(node.process_result["status"]["state"], "FINISHED")
        self.assertNotIn("failure_hint", node.process_result)
        self.assertEqual(node.duration, 60)
        self.assertEqual(node.local_finished_at, completed)
        self.assertEqual(node.sync_source, "callback")
        self.assertIsNotNone(node.external_finished_at)
        self.assertIsNotNone(node.sops_start_time)
        self.assertIsNotNone(node.last_synced_at)

    def test_non_terminal_status_schedules_retry(self):
        risk = self._create_risk(RiskStatus.AUTO_PROCESS, "detail-retry")
        node = self._create_node(
            risk,
            "AutoProcess",
            status=TicketNodeStatus.FINISHED,
            callback_token="detail-retry-token",
            sops_task_id="task-2",
        )
        node.process_result = {"task": {"task_id": "task-2"}, "status": {"state": "FINISHED"}}
        node.save(update_fields=["process_result"])
        with (
            mock.patch(
                "services.web.risk.tasks.api.bk_sops.get_task_status",
                mock.Mock(return_value={"state": "RUNNING"}),
            ),
            mock.patch("services.web.risk.tasks._schedule_callback_detail_refresh") as mock_schedule,
        ):
            refresh_auto_process_detail(str(node.id), retry=0)

        mock_schedule.assert_called_once_with(str(node.id), 1)

    def test_terminal_conflict_does_not_overwrite_confirmed_success(self):
        risk = self._create_risk(RiskStatus.AUTO_PROCESS, "detail-conflict")
        node = self._create_node(
            risk,
            "AutoProcess",
            status=TicketNodeStatus.FINISHED,
            callback_token="detail-conflict-token",
            sops_task_id="task-conflict",
        )
        node.process_result = {"task": {"task_id": "task-conflict"}, "status": {"state": "FINISHED"}}
        node.save(update_fields=["process_result"])
        with (
            mock.patch(
                "services.web.risk.tasks.api.bk_sops.get_task_status",
                mock.Mock(return_value={"state": "FAILED"}),
            ),
            mock.patch("services.web.risk.tasks._schedule_callback_detail_refresh") as mock_schedule,
        ):
            refresh_auto_process_detail(str(node.id), retry=0)

        node.refresh_from_db()
        self.assertEqual(node.process_result["status"]["state"], "FINISHED")
        mock_schedule.assert_called_once_with(str(node.id), 1)

    def test_retry_reset_node_skips_stale_detail_refresh(self):
        risk = self._create_risk(RiskStatus.AUTO_PROCESS, "detail-retried")
        node = self._create_node(
            risk,
            "AutoProcess",
            status=TicketNodeStatus.RUNNING,
            callback_token="detail-retried-token",
            sops_task_id="task-3",
        )
        node.process_result = {"task": {"task_id": "task-3"}, "status": {"state": "RUNNING"}}
        node.save(update_fields=["process_result"])
        with (
            mock.patch("services.web.risk.tasks.api.bk_sops.get_task_status") as mock_get,
            mock.patch("services.web.risk.tasks._schedule_callback_detail_refresh") as mock_schedule,
        ):
            refresh_auto_process_detail(str(node.id), retry=0)

        mock_get.assert_not_called()
        mock_schedule.assert_not_called()


class RetryAutoProcessCallbackLockTest(CallbackEntrypointTestBase):
    def test_retry_callback_not_blocked_by_previous_round_lock(self):
        risk = self._create_risk(RiskStatus.AUTO_PROCESS, "retry-lock-risk")
        node = self._create_node(
            risk,
            "AutoProcess",
            callback_token="retry-token",
            sops_task_id="task-retry",
        )
        node.process_result = {
            "task": {"task_id": "task-retry"},
            "status": {
                "state": "FAILED",
                "children": {"node-1": {"id": "node-1", "state": "FAILED"}},
            },
        }
        node.save(update_fields=["process_result"])
        cache = CursorCache()
        cache.set(f"risk:callback:dispatch:sops:{node.id}:1:false", 1)
        status = {
            "state": "FAILED",
            "children": {"node-1": {"id": "node-1", "state": "FAILED"}},
        }
        with (
            mock.patch("services.web.risk.resources.risk.cache", cache),
            mock.patch(
                "services.web.risk.resources.risk.api.bk_sops.get_task_status",
                mock.Mock(return_value=status),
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
        with (
            mock.patch("services.web.risk.utils.utils.cache", cache),
            mock.patch("services.web.risk.tasks.apply_sops_task_callback.apply_async") as mock_apply,
        ):
            result = dispatch_node_sync(node, source="sops", task_success=False)

        self.assertTrue(result["handled"])
        self.assertEqual(mock_apply.call_args.kwargs["kwargs"]["execution_round"], 2)
