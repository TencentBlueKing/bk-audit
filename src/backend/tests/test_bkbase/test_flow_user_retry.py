"""已结束Flow改图发送失败允许显式用户重试，仍保护活动写者。"""

import json
from contextlib import contextmanager
from copy import deepcopy
from time import time
from types import SimpleNamespace
from unittest import mock

import requests
from bk_resource.exceptions import APIRequestError
from django.db import connection, transaction
from django.test import TestCase, override_settings

from api.bk_base_v4.default import BkBaseV4Resource
from services.web.analyze import tasks
from services.web.analyze.controls.rule_audit import RuleAuditController
from services.web.bkbase import flow, flow_delete, flow_operation
from services.web.bkbase.common import get_bkbase_context
from services.web.bkbase.exceptions import (
    BKBaseException,
    BKBaseFlowOperationPending,
    BKBaseFlowWriteFailed,
    BKBaseResourceMappingError,
)
from services.web.strategy_v2.constants import StrategyStatusChoices, StrategyType
from services.web.strategy_v2.models import Strategy
from services.web.strategy_v2.resources import RetryStrategy
from tests.base import FastTransactionTestCase

BEFORE_EDIT_START = "2026-12-01 08:00:00.100000000 UTC"
EDIT_START = "2026-12-01 08:01:00.100000000 UTC"


@override_settings(BKBASE_API_VERSION="v4", BKBASE_V4_TENANT="tenant_a", BKBASE_V4_NAMESPACE="audit")
class FlowUserRetryTests(FastTransactionTestCase):
    def setUp(self):
        self.ref = {"kind": "Flow", "tenant": "tenant_a", "namespace": "audit", "name": "owned"}
        self.spec = {"nodes": [{"name": "sql", "kind": "StreamNode", "config": {"sql": "SELECT 1"}}]}
        self.strategy = Strategy.objects.create(
            namespace="audit",
            strategy_name="synthetic",
            strategy_type=StrategyType.RULE,
            status=StrategyStatusChoices.UPDATING,
            backend_data={
                "flow_id": 123,
                "retained": {"keep": True},
                "bkbase_v4": {"flow": self.ref, "managed_nodes": ["sql"], "operation_id": "original"},
            },
        )
        self.remote = {
            "kind": "Flow",
            "metadata": {**self.ref, "annotations": {"task_stopped": "true"}},
            "spec": deepcopy(self.spec),
            "status": {"phase": "Ok"},
        }
        self.calls = []
        self.failure = requests.Timeout("synthetic write timeout")
        self.on_write = None
        self.on_get = None
        self.edit_receipt_status = None
        self.edit_rejection = None
        self.lost_edit_request = None
        self.enterContext(mock.patch.object(flow, "resource_lock"))
        self.enterContext(mock.patch.object(BkBaseV4Resource, "build_header", return_value={}))
        self.enterContext(mock.patch("requests.sessions.Session.request", side_effect=self.transport))
        self.requeue = self.enterContext(mock.patch.object(tasks.check_flow_status, "apply_async"))
        self.enterContext(mock.patch.object(tasks, "ErrorMsgHandler"))

    def transport(self, method, url, **kwargs):
        self.assertFalse(connection.in_atomic_block)
        self.assertIn("/v4/tenants/tenant_a/namespaces/audit/flows/owned/", url)
        self.calls.append(method.upper())
        payload = {"result": True, "code": "00"}
        if method.upper() == "PUT":
            if self.on_write:
                self.on_write()
            if self.failure:
                self.lost_edit_request = deepcopy(kwargs["json"])
                raise self.failure
            if self.edit_rejection:
                payload = self.edit_rejection
            else:
                self.remote.update(metadata=deepcopy(kwargs["json"]["metadata"]), spec=deepcopy(kwargs["json"]["spec"]))
        elif self.on_get:
            self.on_get()
        value = deepcopy(self.remote)
        if method.upper() == "PUT" and self.edit_receipt_status:
            value.pop("kind")
            value["status"] = self.edit_receipt_status
        response = requests.Response()
        response.status_code = 200
        response.url = url
        response.request = requests.Request(method, url).prepare()
        response._content = json.dumps({**payload, "data": value}).encode()
        return response

    def edit_graph(self, operation_id="original"):
        desired = deepcopy(self.spec)
        desired["nodes"][0]["config"]["sql"] = "SELECT 2"
        context = {**get_bkbase_context(), "operation_id": operation_id}
        return flow.apply_rule_flow(context, self.strategy, desired)

    def poll_edit(self, expected_status, operation_id="original"):
        tasks.check_flow_status.run(
            self.strategy.pk,
            StrategyStatusChoices.RUNNING,
            StrategyStatusChoices.UPDATE_FAILED,
            StrategyStatusChoices.UPDATING,
            operation_id=operation_id,
        )
        self.strategy.refresh_from_db()
        self.assertEqual(self.strategy.status, expected_status, self.strategy.status_msg)

    def seed_crashed_edit_claim(self, *, expires_at=None, operation_id="original"):
        pending_spec = deepcopy(self.spec)
        pending_spec["nodes"][0]["config"]["sql"] = "SELECT 2"
        receipt = {
            "operation_id": operation_id,
            "ref": deepcopy(self.ref),
            "accepted": None,
            "before": flow._edit_generation(self.remote["status"]),
        }
        marker = {"token": "crashed_writer", "operation_id": operation_id, "outcome_unknown": True}
        if expires_at is not None:
            receipt["claim_expires"] = expires_at
            marker["claim_expires"] = expires_at
        backend = deepcopy(self.strategy.backend_data)
        backend["bkbase_v4"].update(
            operation="wait_running",
            requested_action="update",
            pending_spec=pending_spec,
            edit_receipt=receipt,
            flow_write=marker,
        )
        self.strategy.status = StrategyStatusChoices.UPDATE_FAILED
        self.strategy.backend_data = backend
        self.strategy.save(update_fields=["status", "backend_data"])
        return receipt

    def test_expired_crashed_edit_claim_clears_flow_write_and_receipt_on_explicit_retry_when_remote_stable(self):
        self.remote["status"].update(history_id=20, start_time=BEFORE_EDIT_START)
        self.seed_crashed_edit_claim(expires_at=time() + 300)
        alias = Strategy.objects.create(
            namespace="audit",
            strategy_name="alias",
            strategy_type=StrategyType.RULE,
            status=StrategyStatusChoices.RUNNING,
            backend_data={"bkbase_v4": {"flow": self.ref, "operation_id": "alias"}},
        )

        with self.assertRaises(BKBaseFlowOperationPending):
            flow.lock_strategy_configuration(self.strategy)
        with self.assertRaises(BKBaseFlowOperationPending):
            self.retry_graph_from_product()
        with self.assertRaises(BKBaseFlowOperationPending):
            RuleAuditController(self.strategy.pk).disabled()
        with self.assertRaises(BKBaseFlowOperationPending):
            flow_delete.reserve(self.strategy)
        with self.assertRaises(BKBaseFlowOperationPending):
            RuleAuditController(alias.pk).disabled()
        self.assertEqual(self.calls.count("PUT"), 0)

        self.strategy.status = StrategyStatusChoices.UPDATING
        backend = deepcopy(self.strategy.backend_data)
        backend["bkbase_v4"].pop("flow_write")
        backend["bkbase_v4"]["poll_count"] = flow.BKBASE_V4_MAX_POLLS - 1
        self.strategy.backend_data = backend
        self.strategy.save(update_fields=["status", "backend_data"])
        tasks.check_flow_status.run(
            self.strategy.pk,
            StrategyStatusChoices.RUNNING,
            StrategyStatusChoices.UPDATE_FAILED,
            StrategyStatusChoices.UPDATING,
            operation_id="original",
        )
        self.strategy.refresh_from_db()
        self.assertEqual(self.strategy.status, StrategyStatusChoices.UPDATE_FAILED)
        self.requeue.assert_not_called()
        self.seed_crashed_edit_claim(expires_at=time() + 300)

        self.seed_crashed_edit_claim(expires_at=time() - 1)
        self.remote.update(
            metadata={**self.remote["metadata"], "annotations": {"task_stopped": "false"}},
            spec=deepcopy(self.strategy.backend_data["bkbase_v4"]["pending_spec"]),
        )
        self.remote["status"].update(phase="Pending", history_id=21, start_time=EDIT_START)
        with self.assertRaises(BKBaseFlowOperationPending):
            flow.retry_unresolved_edit(self.strategy)
        with self.assertRaises(BKBaseFlowOperationPending):
            flow.ensure_unresolved_edit_not_applying(self.strategy)
        self.strategy.refresh_from_db()
        self.assertEqual(self.strategy.backend_data["bkbase_v4"]["edit_receipt"]["accepted"], None)
        self.assertIn("flow_write", self.strategy.backend_data["bkbase_v4"])
        self.assertEqual(self.calls.count("PUT"), 0)

        self.remote["status"].update(phase="Ok", history_id=21, start_time=EDIT_START)
        with (
            mock.patch.object(flow.flow_operation, "enqueue_monitor_after_commit") as monitor,
            mock.patch.object(tasks, "_sync_bksec_rule_after_status_change") as sync,
        ):
            self.assertTrue(flow.retry_unresolved_edit(self.strategy))
        monitor.assert_called_once()
        sync.assert_called_once()
        self.strategy.refresh_from_db()
        self.assertEqual(self.strategy.status, StrategyStatusChoices.RUNNING)
        self.assertNotIn("flow_write", self.strategy.backend_data["bkbase_v4"])
        self.assertTrue(self.strategy.backend_data["bkbase_v4"]["edit_receipt"]["confirmed"])
        self.assertEqual(self.calls.count("PUT"), 0)

        self.remote["status"].update(phase="Failed", history_id=21, start_time=EDIT_START)
        self.strategy.status = StrategyStatusChoices.UPDATE_FAILED
        self.strategy.status_msg = ""
        failed_receipt = self.seed_crashed_edit_claim(expires_at=time() - 1)
        failed_receipt["before"] = {"history_id": "20", "start_time": BEFORE_EDIT_START}
        failed_receipt["pending"] = {"history_id": "21"}
        backend = deepcopy(self.strategy.backend_data)
        backend["bkbase_v4"]["edit_receipt"] = failed_receipt
        self.strategy.backend_data = backend
        self.strategy.save(update_fields=["status", "status_msg", "backend_data"])
        with mock.patch.object(tasks, "_sync_bksec_rule_after_status_change") as failed_sync:
            self.assertTrue(flow.retry_unresolved_edit(self.strategy))
        failed_sync.assert_called_once()
        self.strategy.refresh_from_db()
        self.assertEqual(self.strategy.status, StrategyStatusChoices.UPDATE_FAILED)
        self.assertNotIn("flow_write", self.strategy.backend_data["bkbase_v4"])
        self.assertTrue(self.strategy.backend_data["bkbase_v4"]["edit_receipt"]["confirmed_failure"])

        self.remote["status"].update(phase="Ok", history_id=20, start_time=BEFORE_EDIT_START)
        self.remote["metadata"]["annotations"]["task_stopped"] = "true"
        self.remote["spec"] = deepcopy(self.spec)
        self.strategy.status = StrategyStatusChoices.UPDATE_FAILED
        self.strategy.save(update_fields=["status"])
        self.seed_crashed_edit_claim(expires_at=time() - 1)
        old_operation_id = self.strategy.backend_data["bkbase_v4"]["operation_id"]
        self.assertFalse(flow.retry_unresolved_edit(self.strategy))
        self.strategy.refresh_from_db()
        self.assertNotEqual(self.strategy.backend_data["bkbase_v4"]["operation_id"], old_operation_id)
        self.assertIn("pending_spec", self.strategy.backend_data["bkbase_v4"])
        self.assertNotIn("edit_receipt", self.strategy.backend_data["bkbase_v4"])
        self.assertNotIn("flow_write", self.strategy.backend_data["bkbase_v4"])
        tasks.check_flow_status.run(
            self.strategy.pk,
            StrategyStatusChoices.RUNNING,
            StrategyStatusChoices.UPDATE_FAILED,
            StrategyStatusChoices.UPDATING,
            operation_id=old_operation_id,
        )
        self.requeue.assert_not_called()
        self.assertEqual(self.calls.count("PUT"), 0)
        self.failure = None
        self.retry_graph_from_product()
        self.strategy.refresh_from_db()
        self.assertNotEqual(self.strategy.backend_data["bkbase_v4"]["operation_id"], "original")
        self.assertEqual(self.calls.count("PUT"), 1)

    def test_legacy_edit_claim_without_lease_stays_protected_and_does_not_crash(self):
        self.seed_crashed_edit_claim()
        self.assertFalse(flow_operation.is_claim_expired(self.strategy.backend_data["bkbase_v4"]["edit_receipt"]))
        with self.assertRaises(BKBaseFlowOperationPending):
            flow.retry_unresolved_edit(self.strategy)
        with self.assertRaises(BKBaseFlowOperationPending):
            flow.ensure_unresolved_edit_not_applying(self.strategy)
        with self.assertRaises(BKBaseFlowOperationPending):
            flow_delete.reserve(self.strategy)
        self.assertEqual(self.calls.count("PUT"), 0)

    def test_legacy_tenant_write_timestamp_recovers_only_after_expiring_and_checking_flow(self):
        self.remote["status"].update(history_id=20, start_time=BEFORE_EDIT_START)
        self.seed_crashed_edit_claim()
        backend = self.strategy.backend_data
        writer = backend["bkbase_v4"]["flow_write"]
        writer["started_at"] = time()
        self.strategy.save(update_fields=["backend_data"])

        with self.assertRaises(BKBaseFlowOperationPending):
            flow.retry_unresolved_edit(self.strategy)
        self.assertEqual(self.calls.count("GET"), 0)

        writer["started_at"] -= flow_operation.BKBASE_V4_WRITE_CLAIM_TTL_SECONDS + 1
        self.strategy.save(update_fields=["backend_data"])
        self.remote["status"]["phase"] = "Pending"
        with self.assertRaises(BKBaseFlowOperationPending):
            flow.retry_unresolved_edit(self.strategy)
        self.assertIn("flow_write", self.strategy.backend_data["bkbase_v4"])

        self.remote["status"]["phase"] = "Ok"
        self.assertFalse(flow.retry_unresolved_edit(self.strategy))
        self.strategy.refresh_from_db()
        self.assertNotIn("flow_write", self.strategy.backend_data["bkbase_v4"])
        self.assertNotIn("edit_receipt", self.strategy.backend_data["bkbase_v4"])
        self.assertEqual(self.calls.count("PUT"), 0)

    def test_concurrent_edit_readback_merges_late_same_generation_start_time(self):
        self.remote["status"].update(history_id=20, start_time=BEFORE_EDIT_START)
        snapshot = self.seed_crashed_edit_claim(expires_at=time() - 1)
        current = deepcopy(snapshot)
        current["pending"] = {"history_id": "21"}
        backend = deepcopy(self.strategy.backend_data)
        backend["bkbase_v4"]["edit_receipt"] = current
        self.strategy.backend_data = backend
        self.strategy.save(update_fields=["backend_data"])

        self.assertFalse(
            flow._record_edit_readback(
                self.strategy,
                snapshot,
                generation={"history_id": "22", "start_time": EDIT_START},
                pending={"start_time": EDIT_START},
            )
        )
        self.assertFalse(
            flow._record_edit_readback(
                self.strategy,
                snapshot,
                generation={"start_time": "2026-12-01 08:02:00.100000000 UTC"},
                pending={"start_time": "2026-12-01 08:02:00.100000000 UTC"},
            )
        )
        self.assertTrue(
            flow._record_edit_readback(
                self.strategy,
                snapshot,
                generation={"history_id": "21", "start_time": EDIT_START},
                pending={"start_time": EDIT_START},
            )
        )
        self.strategy.refresh_from_db()
        self.assertEqual(
            self.strategy.backend_data["bkbase_v4"]["edit_receipt"]["pending"],
            {"history_id": "21", "start_time": EDIT_START},
        )

        backend = deepcopy(self.strategy.backend_data)
        backend["bkbase_v4"].update(operation_id="newer", edit_receipt={"operation_id": "newer", "accepted": None})
        self.strategy.backend_data = backend
        self.strategy.save(update_fields=["backend_data"])
        self.assertFalse(flow._record_edit_readback(self.strategy, snapshot, confirmed=True))
        self.strategy.refresh_from_db()
        self.assertEqual(
            self.strategy.backend_data["bkbase_v4"]["edit_receipt"], {"operation_id": "newer", "accepted": None}
        )

    def test_expired_no_message_new_ok_generation_is_not_treated_as_stable_old_state(self):
        self.remote["status"].update(phase="Ok", history_id=20, start_time=BEFORE_EDIT_START)
        self.seed_crashed_edit_claim(expires_at=time() - 1)
        self.remote.update(
            metadata={**self.remote["metadata"], "annotations": {"task_stopped": "false"}},
            spec=deepcopy(self.strategy.backend_data["bkbase_v4"]["pending_spec"]),
        )
        self.remote["status"].update(phase="Ok", history_id=21, start_time=EDIT_START)

        with self.assertRaises(BKBaseFlowOperationPending) as error:
            flow.retry_unresolved_edit(self.strategy)
        self.assertIn("无法确认上一笔 Flow 编辑结果", str(error.exception))
        with self.assertRaises(BKBaseFlowOperationPending):
            flow.ensure_unresolved_edit_not_applying(self.strategy)
        self.strategy.refresh_from_db()
        self.assertIn("flow_write", self.strategy.backend_data["bkbase_v4"])
        self.assertTrue(flow._unresolved_edit(self.strategy.backend_data["bkbase_v4"]))
        self.assertEqual(self.calls.count("PUT"), 0)

    def test_expired_edit_claim_celery_pending_poll_stops_without_requeue_or_put(self):
        self.remote["status"].update(phase="Ok", history_id=20, start_time=BEFORE_EDIT_START)
        self.seed_crashed_edit_claim(expires_at=time() - 1)
        self.remote.update(
            metadata={**self.remote["metadata"], "annotations": {"task_stopped": "false"}},
            spec=deepcopy(self.strategy.backend_data["bkbase_v4"]["pending_spec"]),
        )
        self.remote["status"].update(phase="Pending", history_id=21, start_time=EDIT_START)
        self.strategy.status = StrategyStatusChoices.UPDATING
        self.strategy.save(update_fields=["status"])

        with mock.patch.object(tasks, "_sync_bksec_rule_after_status_change"):
            tasks.check_flow_status.run(
                self.strategy.pk,
                StrategyStatusChoices.RUNNING,
                StrategyStatusChoices.UPDATE_FAILED,
                StrategyStatusChoices.UPDATING,
                operation_id="original",
            )

        self.strategy.refresh_from_db()
        self.assertEqual(self.strategy.status, StrategyStatusChoices.UPDATE_FAILED)
        self.assertIn("flow_write", self.strategy.backend_data["bkbase_v4"])
        self.assertFalse(self.strategy.backend_data["bkbase_v4"]["edit_receipt"].get("confirmed"))
        self.requeue.assert_not_called()
        self.assertEqual(self.calls.count("GET"), 1)
        self.assertEqual(self.calls.count("PUT"), 0)

    def test_expired_edit_claim_celery_terminal_poll_clears_writer_with_status(self):
        self.remote["status"].update(phase="Ok", history_id=20, start_time=BEFORE_EDIT_START)
        self.seed_crashed_edit_claim(expires_at=time() - 1)
        backend = deepcopy(self.strategy.backend_data)
        backend["bkbase_v4"]["edit_receipt"]["pending"] = {"history_id": "21"}
        self.strategy.backend_data = backend
        self.strategy.save(update_fields=["backend_data"])
        self.remote.update(
            metadata={**self.remote["metadata"], "annotations": {"task_stopped": "false"}},
            spec=deepcopy(self.strategy.backend_data["bkbase_v4"]["pending_spec"]),
        )
        self.remote["status"].update(phase="Ok", history_id=21, start_time=EDIT_START)
        self.strategy.status = StrategyStatusChoices.UPDATING
        self.strategy.save(update_fields=["status"])

        with (
            mock.patch.object(flow_operation, "enqueue_monitor_after_commit") as monitor,
            mock.patch.object(tasks, "_sync_bksec_rule_after_status_change"),
        ):
            tasks.check_flow_status.run(
                self.strategy.pk,
                StrategyStatusChoices.RUNNING,
                StrategyStatusChoices.UPDATE_FAILED,
                StrategyStatusChoices.UPDATING,
                operation_id="original",
            )

        monitor.assert_called_once()
        self.strategy.refresh_from_db()
        self.assertEqual(self.strategy.status, StrategyStatusChoices.RUNNING)
        self.assertTrue(self.strategy.backend_data["bkbase_v4"]["edit_receipt"]["confirmed"])
        self.assertNotIn("flow_write", self.strategy.backend_data["bkbase_v4"])
        self.assertNotIn("pending_spec", self.strategy.backend_data["bkbase_v4"])
        self.requeue.assert_not_called()
        self.assertEqual(self.calls.count("GET"), 1)
        self.assertEqual(self.calls.count("PUT"), 0)

    def test_terminal_readback_clears_expired_writer_before_status_persist(self):
        self.remote["status"].update(phase="Ok", history_id=21, start_time=EDIT_START)
        self.remote["metadata"]["annotations"]["task_stopped"] = "false"
        receipt = self.seed_crashed_edit_claim(expires_at=time() - 1)
        receipt["pending"] = {"history_id": "21"}
        backend = deepcopy(self.strategy.backend_data)
        backend["bkbase_v4"]["edit_receipt"] = receipt
        self.strategy.backend_data = backend
        self.strategy.status = StrategyStatusChoices.UPDATING
        self.strategy.save(update_fields=["status", "backend_data"])

        self.assertTrue(
            flow._record_edit_readback(
                self.strategy,
                receipt,
                generation={"history_id": "21", "start_time": EDIT_START},
                confirmed=True,
            )
        )
        self.strategy.refresh_from_db()
        self.assertTrue(self.strategy.backend_data["bkbase_v4"]["edit_receipt"]["confirmed"])
        self.assertNotIn("flow_write", self.strategy.backend_data["bkbase_v4"])

        with mock.patch.object(tasks, "_sync_bksec_rule_after_status_change"):
            tasks.check_flow_status.run(
                self.strategy.pk,
                StrategyStatusChoices.RUNNING,
                StrategyStatusChoices.UPDATE_FAILED,
                StrategyStatusChoices.UPDATING,
                operation_id="original",
            )

        self.strategy.refresh_from_db()
        self.assertEqual(self.strategy.status, StrategyStatusChoices.RUNNING)
        self.assertEqual(self.calls.count("GET"), 1)
        self.assertEqual(self.calls.count("PUT"), 0)

    def test_pure_request_reuses_held_resource_lock_for_expired_edit_check(self):
        self.remote["status"].update(phase="Ok", history_id=20, start_time=BEFORE_EDIT_START)
        self.seed_crashed_edit_claim(expires_at=time() - 1)
        backend = deepcopy(self.strategy.backend_data)
        backend["bkbase_v4"].pop("pending_spec", None)
        self.strategy.backend_data = backend
        self.strategy.save(update_fields=["backend_data"])
        lock_state = {"held": False}

        @contextmanager
        def non_reentrant_lock(_context, _ref):
            self.assertFalse(lock_state["held"])
            lock_state["held"] = True
            try:
                yield
            finally:
                lock_state["held"] = False

        with (
            mock.patch.object(flow, "resource_lock", side_effect=non_reentrant_lock) as lock,
            mock.patch.object(flow_operation, "enqueue"),
        ):
            flow_operation.request(self.strategy, "stop")

        self.assertEqual(lock.call_count, 1)
        self.assertFalse(lock_state["held"])

    def test_stale_pending_is_separated_from_get_failure_on_stop_delete_and_retry(self):
        self.remote["status"].update(phase="Pending", history_id=20, start_time=BEFORE_EDIT_START)
        receipt = self.seed_crashed_edit_claim(expires_at=time() - 1)
        observed = flow._observe_flow_edit({**get_bkbase_context(), "operation_id": "original"}, self.strategy, receipt)
        self.assertTrue(observed["stale_pending"])
        self.assertFalse(observed["get_failed"])
        with mock.patch.object(flow, "get_rule_flow_status", side_effect=APIRequestError("read failed")):
            failed_observation = flow._observe_flow_edit(
                {**get_bkbase_context(), "operation_id": "original"}, self.strategy, receipt
            )
        self.assertTrue(failed_observation["get_failed"])
        self.assertFalse(failed_observation["stale_pending"])
        for attempt in (
            lambda: RuleAuditController(self.strategy.pk).disabled(),
            lambda: flow_delete.reserve(self.strategy),
            lambda: flow.retry_unresolved_edit(self.strategy),
        ):
            with self.assertRaises(BKBaseFlowOperationPending) as error:
                attempt()
            self.assertNotIn("Flow 正在应用中", str(error.exception))
        self.strategy.refresh_from_db()
        self.assertIn("flow_write", self.strategy.backend_data["bkbase_v4"])

        for attempt in (
            lambda: RuleAuditController(self.strategy.pk).disabled(),
            lambda: flow_delete.reserve(self.strategy),
            lambda: flow.retry_unresolved_edit(self.strategy),
        ):
            with mock.patch.object(flow, "get_rule_flow_status", side_effect=APIRequestError("read failed")):
                with self.assertRaises(BKBaseFlowOperationPending) as error:
                    attempt()
            self.assertIn("无法核实", str(error.exception))
        self.strategy.refresh_from_db()
        self.assertIn("flow_write", self.strategy.backend_data["bkbase_v4"])

    def test_recovered_unknown_edit_enqueues_monitor_with_updated_configuration(self):
        operation_id = "recovered_edit"
        self.strategy.status = StrategyStatusChoices.UPDATE_FAILED
        self.strategy.backend_data = {
            "flow_id": 123,
            "retained": {"keep": True},
            "bkbase_v4": {
                "flow": self.ref,
                "managed_nodes": ["sql"],
                "operation_id": operation_id,
                "pending_spec": {"nodes": [{"name": "sql", "kind": "StreamNode", "config": {"sql": "SELECT 2"}}]},
                "edit_receipt": {"operation_id": operation_id, "accepted": None, "confirmed": True},
            },
        }
        self.strategy.save(update_fields=["status", "backend_data"])

        with mock.patch.object(tasks.toggle_monitor, "delay") as toggle_monitor:
            with transaction.atomic():
                with TestCase.captureOnCommitCallbacks(execute=True):
                    self.assertTrue(
                        flow.persist_operation_status(self.strategy, operation_id, StrategyStatusChoices.RUNNING)
                    )

                saved = Strategy.objects.get(pk=self.strategy.pk)
                self.assertEqual(saved.status, StrategyStatusChoices.RUNNING)
                self.assertNotIn("pending_spec", saved.backend_data["bkbase_v4"])
                transaction.set_rollback(True)
        toggle_monitor.assert_called_once_with(strategy_id=self.strategy.pk, is_active=True, operation_id=operation_id)

    def begin_edit(self, **receipt):
        self.failure = None
        self.edit_receipt_status = {"phase": "Pending", **receipt}
        self.remote["status"].update(history_id=20, start_time=BEFORE_EDIT_START)
        old = deepcopy(self.remote)
        self.edit_graph()
        return old

    def test_edit_ignores_old_ok_and_failed_but_accepts_same_history_direct_ok(self):
        old = self.begin_edit(history_id=21)
        edited = deepcopy(self.remote)
        self.remote = old
        self.poll_edit(StrategyStatusChoices.UPDATING)
        self.remote["metadata"]["annotations"]["task_stopped"] = "false"
        self.poll_edit(StrategyStatusChoices.UPDATING)
        self.remote["status"].update(phase="Failed", message="old failure")
        self.poll_edit(StrategyStatusChoices.UPDATING)
        self.remote = edited
        self.remote["spec"]["nodes"][0]["config"]["sql"] = "SELECT 2 /* normalized */"
        self.remote["metadata"]["labels"] = {"maintained": "yes"}
        self.remote["status"].update(history_id="21", phase="Ok")
        self.poll_edit(StrategyStatusChoices.RUNNING)
        self.assertEqual(self.calls.count("PUT"), 1)

    def test_edit_reports_only_current_history_failure(self):
        self.begin_edit(history_id=21)
        self.remote["status"].update(history_id=21, phase="Failed", message="current graph failed")
        self.poll_edit(StrategyStatusChoices.UPDATE_FAILED)
        self.assertEqual(self.strategy.status_msg, "current graph failed")
        self.assertEqual(self.calls.count("PUT"), 1)

    def test_edit_waits_for_bound_ref_and_correlates_a_missing_terminal_history(self):
        self.begin_edit(history_id=21)
        self.remote["metadata"]["name"] = "other_flow"
        self.remote["status"].update(history_id=21, phase="Ok")
        self.poll_edit(StrategyStatusChoices.UPDATING)
        self.remote["metadata"]["name"] = self.ref["name"]
        self.remote["status"].pop("history_id")
        self.poll_edit(StrategyStatusChoices.UPDATING)
        self.remote["status"].update(history_id=21, phase="Pending", start_time=EDIT_START)
        self.poll_edit(StrategyStatusChoices.UPDATING)
        self.remote["status"].update(phase="Ok", history_id=22)
        self.poll_edit(StrategyStatusChoices.UPDATING)
        self.remote["status"].pop("history_id")
        self.poll_edit(StrategyStatusChoices.RUNNING)
        self.assertEqual(self.calls.count("PUT"), 1)

    def test_edit_enriches_partial_pending_evidence_for_same_generation(self):
        self.begin_edit()
        self.remote["status"].update(phase="Pending", history_id=21, start_time=BEFORE_EDIT_START)
        self.poll_edit(StrategyStatusChoices.UPDATING)
        self.assertEqual(
            self.strategy.backend_data["bkbase_v4"]["edit_receipt"]["pending"],
            {"history_id": "21"},
        )
        self.remote["status"].update(phase="Pending", history_id=21, start_time=EDIT_START)
        self.poll_edit(StrategyStatusChoices.UPDATING)
        self.assertEqual(
            self.strategy.backend_data["bkbase_v4"]["edit_receipt"]["pending"],
            {"history_id": "21", "start_time": EDIT_START},
        )
        self.remote["status"].update(phase="Ok", start_time=EDIT_START)
        self.remote["status"].pop("history_id")
        self.poll_edit(StrategyStatusChoices.RUNNING)
        self.assertEqual(self.calls.count("PUT"), 1)

    def test_edit_terminal_read_cannot_update_a_superseding_operation(self):
        self.begin_edit(history_id=21)
        self.remote["status"].update(history_id=21, phase="Ok")

        def supersede():
            self.on_get = None
            backend = deepcopy(self.strategy.backend_data)
            backend["bkbase_v4"].update(operation_id="newer", poll_count=0)
            Strategy.objects.filter(pk=self.strategy.pk).update(
                backend_data=backend, status=StrategyStatusChoices.DISABLED
            )

        self.on_get = supersede
        self.poll_edit(StrategyStatusChoices.DISABLED)
        self.assertEqual(self.strategy.backend_data["bkbase_v4"]["operation_id"], "newer")
        self.assertEqual(self.strategy.backend_data["bkbase_v4"]["poll_count"], 0)
        self.assertEqual(self.calls.count("PUT"), 1)

    def test_late_same_edit_poll_does_not_regress_confirmed_running(self):
        self.begin_edit(history_id=21)
        self.remote["status"].update(history_id=21, phase="Pending", start_time=EDIT_START)
        persist = flow.persist_operation_status

        def finish_faster_poll_before_updating(strategy, operation_id, status, message):
            if status == StrategyStatusChoices.UPDATING:
                self.remote["status"]["phase"] = "Ok"
                self.poll_edit(StrategyStatusChoices.RUNNING)
            return persist(strategy, operation_id, status, message)

        with mock.patch.object(flow, "persist_operation_status", side_effect=finish_faster_poll_before_updating):
            self.poll_edit(StrategyStatusChoices.RUNNING)
        self.requeue.assert_not_called()
        self.assertFalse(persist(self.strategy, "original", StrategyStatusChoices.UPDATE_FAILED, "late timeout"))
        self.strategy.refresh_from_db()
        self.assertEqual(self.strategy.status, StrategyStatusChoices.RUNNING)
        self.assertNotEqual(self.strategy.status_msg, "late timeout")
        self.assertEqual(self.calls.count("PUT"), 1)

    def test_late_same_edit_poll_does_not_regress_confirmed_platform_failure(self):
        self.begin_edit(history_id=21)
        self.remote["status"].update(history_id=21, phase="Pending", start_time=EDIT_START)
        persist = flow.persist_operation_status

        def finish_faster_poll_before_updating(strategy, operation_id, status, message):
            if status == StrategyStatusChoices.UPDATING:
                self.remote["status"].update(phase="Failed", message="current graph failed")
                self.poll_edit(StrategyStatusChoices.UPDATE_FAILED)
            return persist(strategy, operation_id, status, message)

        with mock.patch.object(flow, "persist_operation_status", side_effect=finish_faster_poll_before_updating):
            self.poll_edit(StrategyStatusChoices.UPDATE_FAILED)
        self.requeue.assert_not_called()
        self.assertFalse(persist(self.strategy, "original", StrategyStatusChoices.UPDATE_FAILED, "late timeout"))
        self.strategy.refresh_from_db()
        self.assertEqual(self.strategy.status_msg, "current graph failed")
        self.remote["status"]["phase"] = "Pending"
        observed = flow.advance_rule_flow({**get_bkbase_context(), "operation_id": "original"}, self.strategy)
        self.assertEqual(observed["message"], "current graph failed")
        self.assertEqual(self.calls.count("PUT"), 1)

    def test_edit_without_history_needs_correlated_pending_transition(self):
        self.begin_edit()
        self.remote["status"].pop("history_id")
        self.poll_edit(StrategyStatusChoices.UPDATING)
        self.remote["status"].update(phase="Pending", start_time="2026-12-01 07:59:00.100000000 UTC")
        self.poll_edit(StrategyStatusChoices.UPDATING)
        self.remote["status"]["phase"] = "Ok"
        self.poll_edit(StrategyStatusChoices.UPDATING)
        self.remote["status"].update(phase="Pending", start_time=EDIT_START)
        self.poll_edit(StrategyStatusChoices.UPDATING)
        self.remote["status"].update(phase="Ok", start_time=BEFORE_EDIT_START)
        self.poll_edit(StrategyStatusChoices.UPDATING)
        self.remote["status"]["start_time"] = EDIT_START
        self.poll_edit(StrategyStatusChoices.RUNNING)
        self.assertEqual(self.calls.count("PUT"), 1)

    def test_legacy_wait_running_observes_without_edit_receipt_or_another_put(self):
        backend = deepcopy(self.strategy.backend_data)
        backend["bkbase_v4"].update(operation="wait_running", requested_action="start")
        self.strategy.backend_data = backend
        self.strategy.save(update_fields=["backend_data"])
        self.remote["metadata"]["annotations"]["task_stopped"] = "false"
        self.poll_edit(StrategyStatusChoices.RUNNING)
        self.assertEqual(self.calls.count("PUT"), 0)

    def test_rejected_edit_can_be_resent_by_a_new_product_retry(self):
        self.edit_rejection = {"result": False, "code": "1500105"}
        self.failure = None
        with self.assertRaises(BKBaseFlowWriteFailed):
            self.edit_graph()
        self.strategy.refresh_from_db()
        self.assertIs(self.strategy.backend_data["bkbase_v4"]["edit_receipt"]["accepted"], False)
        self.edit_graph()
        self.poll_edit(StrategyStatusChoices.UPDATE_FAILED)
        self.assertEqual(self.calls.count("PUT"), 1)
        self.edit_rejection = None
        self.retry_graph_from_product()
        self.assertNotEqual(self.strategy.backend_data["bkbase_v4"]["operation_id"], "original")
        self.assertEqual(self.calls.count("PUT"), 2)

    def test_rejected_edit_retains_pending_spec_so_disable_then_enable_publishes_new_graph(self):
        self.edit_rejection = {"result": False, "code": "1500105"}
        self.failure = None
        with self.assertRaises(BKBaseFlowWriteFailed):
            self.edit_graph()
        self.strategy.refresh_from_db()
        self.assertEqual(
            self.strategy.backend_data["bkbase_v4"]["pending_spec"]["nodes"][0]["config"]["sql"],
            "SELECT 2",
        )
        self.poll_edit(StrategyStatusChoices.UPDATE_FAILED)
        self.assertEqual(self.calls.count("PUT"), 1)
        self.edit_rejection = None
        self.remote["metadata"]["annotations"]["task_stopped"] = "false"
        self.remote["status"].update(phase="Ok", history_id=20, start_time=BEFORE_EDIT_START)
        controller = SimpleNamespace(strategy=self.strategy, check_flow_status=mock.Mock())
        # 停用时保留未发布的 pending_spec，再启用时必须发布新图而非纯启动旧 SQL。
        flow.toggle_controller(controller, "stop")
        self.strategy.refresh_from_db()
        self.assertEqual(self.remote["metadata"]["annotations"]["task_stopped"], "true")
        self.assertEqual(
            self.strategy.backend_data["bkbase_v4"]["pending_spec"]["nodes"][0]["config"]["sql"],
            "SELECT 2",
        )
        self.strategy.status = StrategyStatusChoices.DISABLED
        self.strategy.save(update_fields=["status"])
        self.remote["status"].update(phase="Ok", history_id=21, start_time=BEFORE_EDIT_START)
        self.edit_receipt_status = {"phase": "Pending", "history_id": 22}
        flow.toggle_controller(controller, "start")
        self.strategy.refresh_from_db()
        self.assertEqual(self.remote["spec"]["nodes"][0]["config"]["sql"], "SELECT 2")
        self.assertNotIn("pending_spec", self.strategy.backend_data["bkbase_v4"])

    def test_non_allowlisted_business_rejection_fails_fast_and_allows_retry(self):
        self.edit_rejection = {"result": False, "code": "1500999"}
        self.failure = None
        with self.assertRaises(BKBaseFlowWriteFailed) as error:
            self.edit_graph()
        self.assertIn("1500999", str(error.exception))
        self.strategy.refresh_from_db()
        receipt = self.strategy.backend_data["bkbase_v4"]["edit_receipt"]
        self.assertIs(receipt["accepted"], False)
        self.poll_edit(StrategyStatusChoices.UPDATE_FAILED)
        self.assertEqual(self.calls.count("PUT"), 1)
        self.edit_rejection = None
        self.retry_graph_from_product()
        self.assertNotEqual(self.strategy.backend_data["bkbase_v4"]["operation_id"], "original")
        self.assertEqual(self.calls.count("PUT"), 2)

    def begin_unknown_edit_from_product(self):
        self.remote["status"].update(history_id=20, start_time=BEFORE_EDIT_START)
        self.retry_graph_from_product()
        self.assertEqual(self.strategy.status, StrategyStatusChoices.UPDATING)
        self.failure = None
        return self.strategy.backend_data["bkbase_v4"]["operation_id"]

    def test_product_retry_observes_the_original_edit_that_applied_after_timeout(self):
        operation_id = self.begin_unknown_edit_from_product()
        self.remote.update(metadata=self.lost_edit_request["metadata"], spec=self.lost_edit_request["spec"])
        self.remote["status"].update(phase="Pending", history_id=21, start_time=EDIT_START)
        with self.assertRaises(BKBaseFlowOperationPending):
            self.retry_graph_from_product()
        with mock.patch.object(flow, "BKBASE_V4_MAX_POLLS", 1):
            self.poll_edit(StrategyStatusChoices.UPDATE_FAILED, operation_id)
        self.remote["status"]["phase"] = "Ok"
        with (
            mock.patch.object(flow.flow_operation, "enqueue_monitor_after_commit") as monitor,
            mock.patch.object(tasks, "_sync_bksec_rule_after_status_change") as sync,
        ):
            self.retry_graph_from_product()
        monitor.assert_called_once()
        sync.assert_called_once()
        self.assertEqual(self.strategy.status, StrategyStatusChoices.RUNNING)
        self.assertEqual(self.strategy.backend_data["bkbase_v4"]["operation_id"], operation_id)
        self.assertEqual(self.calls.count("PUT"), 1)

        self.remote["metadata"]["annotations"]["task_stopped"] = "true"
        self.edit_receipt_status = {"phase": "Pending", "history_id": 22}
        self.retry_graph_from_product(sql="SELECT 3")
        next_operation = self.strategy.backend_data["bkbase_v4"]["operation_id"]
        self.assertNotEqual(next_operation, operation_id)
        self.assertEqual(self.remote["spec"]["nodes"][0]["config"]["sql"], "SELECT 3")
        self.poll_edit(StrategyStatusChoices.UPDATING, next_operation)
        self.remote["status"]["history_id"] = 22
        self.poll_edit(StrategyStatusChoices.RUNNING, next_operation)
        self.assertEqual(self.calls.count("PUT"), 2)

    def test_product_retry_resends_when_timeout_edit_never_reached_platform(self):
        operation_id = self.begin_unknown_edit_from_product()
        with mock.patch.object(flow, "BKBASE_V4_MAX_POLLS", 1):
            self.poll_edit(StrategyStatusChoices.UPDATE_FAILED, operation_id)
        self.assertIn("受理结果未知", self.strategy.status_msg)
        self.calls.clear()
        self.edit_receipt_status = {"phase": "Pending", "history_id": 21}
        self.retry_graph_from_product()
        self.strategy.refresh_from_db()
        next_operation = self.strategy.backend_data["bkbase_v4"]["operation_id"]
        self.assertNotEqual(next_operation, operation_id)
        self.assertEqual(self.calls.count("PUT"), 1)
        self.assertEqual(self.remote["spec"]["nodes"][0]["config"]["sql"], "SELECT 2")
        self.remote["status"].update(phase="Ok", history_id=21)
        self.poll_edit(StrategyStatusChoices.RUNNING, next_operation)

    def test_product_retry_converges_without_put_when_timeout_edit_already_applied_without_history(self):
        operation_id = self.begin_unknown_edit_from_product()
        with mock.patch.object(flow, "BKBASE_V4_MAX_POLLS", 1):
            self.poll_edit(StrategyStatusChoices.UPDATE_FAILED, operation_id)
        self.remote.update(metadata=self.lost_edit_request["metadata"], spec=self.lost_edit_request["spec"])
        self.remote["status"].update(phase="Ok", history_id=21, start_time=EDIT_START)
        self.calls.clear()
        self.retry_graph_from_product()
        self.strategy.refresh_from_db()
        next_operation = self.strategy.backend_data["bkbase_v4"]["operation_id"]
        self.assertEqual(self.calls.count("PUT"), 0)
        self.poll_edit(StrategyStatusChoices.RUNNING, next_operation)

    def test_controller_stop_blocked_while_updating_and_allowed_after_timeout_failure(self):
        operation_id = self.begin_unknown_edit_from_product()
        alias = Strategy.objects.create(
            namespace="audit",
            strategy_name="alias",
            strategy_type=StrategyType.RULE,
            status=StrategyStatusChoices.RUNNING,
            backend_data={"bkbase_v4": {"flow": self.ref, "operation_id": "alias"}},
        )
        # 仍在 UPDATING 处理中时，策略自身与同 Ref 别名均不允许并发换代。
        for strategy in (self.strategy, alias):
            with self.subTest(phase="updating", strategy=strategy.pk), self.assertRaises(BKBaseFlowOperationPending):
                RuleAuditController(strategy.pk).disabled()
        with mock.patch.object(flow, "BKBASE_V4_MAX_POLLS", 1):
            self.poll_edit(StrategyStatusChoices.UPDATE_FAILED, operation_id)
        # 落入 UPDATE_FAILED 但远端仍在 Pending/Reconciling 时，停用与删除均不得换代丢回执或补发 PUT。
        self.remote.update(metadata=self.lost_edit_request["metadata"], spec=self.lost_edit_request["spec"])
        self.remote["status"].update(phase="Pending", history_id=21, start_time=EDIT_START)
        for strategy in (self.strategy, alias):
            with (
                self.subTest(phase="remote_pending_stop", strategy=strategy.pk),
                self.assertRaises(BKBaseFlowOperationPending),
            ):
                RuleAuditController(strategy.pk).disabled()
            with (
                self.subTest(phase="remote_pending_delete", strategy=strategy.pk),
                self.assertRaises(BKBaseFlowOperationPending),
            ):
                flow_delete.reserve(strategy)
        self.strategy.refresh_from_db()
        self.assertEqual(self.strategy.backend_data["bkbase_v4"]["operation_id"], operation_id)
        self.assertIsNone(self.strategy.backend_data["bkbase_v4"]["edit_receipt"]["accepted"])
        self.assertEqual(self.calls.count("PUT"), 1)
        # 远端稳定后不再锁死，允许走 UpdateStrategy 的预约与后续 prepare_controller_update 链路。
        self.remote["metadata"]["annotations"]["task_stopped"] = "true"
        self.remote["status"].update(phase="Ok", history_id=20, start_time=BEFORE_EDIT_START)
        flow.ensure_unresolved_edit_not_applying(self.strategy)
        flow.lock_strategy_configuration(self.strategy)
        flow.reserve_configuration_update(self.strategy, need_update_remote=True, draft_save=False)
        self.strategy.refresh_from_db()
        self.assertEqual(self.strategy.status, StrategyStatusChoices.UPDATING)
        self.assertNotIn("edit_receipt", self.strategy.backend_data["bkbase_v4"])
        flow.prepare_controller_update(self.strategy, StrategyStatusChoices.UPDATING)
        self.strategy.refresh_from_db()
        self.assertEqual(self.strategy.status, StrategyStatusChoices.UPDATING)
        self.assertEqual(self.calls.count("PUT"), 1)

    def send(self):
        context = get_bkbase_context()
        context["operation_id"] = self.strategy.backend_data["bkbase_v4"]["operation_id"]
        return flow._write_flow_request(
            context,
            self.strategy,
            flow.api.bk_base_v4.flow_update,
            tenant="tenant_a",
            namespace="audit",
            name="owned",
            metadata=deepcopy(self.remote["metadata"]),
            spec=deepcopy(self.spec),
            status=None,
        )

    def controller(self):
        return SimpleNamespace(
            strategy=self.strategy, _update_or_create_bkbase_flow=self.send, check_flow_status=mock.Mock()
        )

    def test_finished_write_failure_is_failed_and_allows_explicit_retry(self):
        def during_send():
            current = Strategy.objects.get(pk=self.strategy.pk)
            self.assertTrue(current.backend_data["bkbase_v4"]["flow_write"])
            with self.assertRaises(BKBaseFlowOperationPending):
                flow.prepare_controller_update(current, StrategyStatusChoices.UPDATING)

        self.on_write = during_send
        try:
            flow.update_or_create_controller(self.controller(), StrategyStatusChoices.UPDATING)
        except (APIRequestError, BKBaseException):
            pass
        self.strategy.refresh_from_db()
        self.assertEqual(self.strategy.status, StrategyStatusChoices.UPDATE_FAILED)
        self.assertNotIn("flow_write", self.strategy.backend_data["bkbase_v4"])
        previous = self.strategy.backend_data["bkbase_v4"]["operation_id"]
        self.failure = self.on_write = None
        flow.prepare_controller_update(self.strategy, StrategyStatusChoices.UPDATING)
        flow.update_or_create_controller(self.controller(), StrategyStatusChoices.UPDATING)
        self.assertNotEqual(self.strategy.backend_data["bkbase_v4"]["operation_id"], previous)
        self.assertEqual(self.calls.count("PUT"), 2)
        self.assertEqual(self.strategy.backend_data["flow_id"], 123)
        self.assertEqual(self.strategy.backend_data["retained"], {"keep": True})

    def test_pending_graph_write_timeout_requeues_readback_without_another_put(self):
        backend = deepcopy(self.strategy.backend_data)
        backend["bkbase_v4"].update(
            pending_spec={"nodes": [{"name": "sql", "kind": "StreamNode", "config": {"sql": "SELECT 2"}}]},
            operation="wait_stopped",
            requested_action="update",
            poll_count=0,
        )
        self.strategy.backend_data = backend
        self.strategy.save(update_fields=["backend_data"])
        self.poll_edit(StrategyStatusChoices.UPDATING)
        self.assertNotIn("flow_write", self.strategy.backend_data["bkbase_v4"])
        self.assertEqual(self.calls.count("PUT"), 1)
        self.requeue.assert_called_once()
        self.assertEqual(self.requeue.call_args.kwargs["kwargs"]["operation_id"], "original")
        self.poll_edit(StrategyStatusChoices.UPDATING)
        self.assertEqual(self.calls.count("PUT"), 1)

    def test_interrupted_sender_keeps_its_guard(self):
        self.failure = SystemExit("synthetic interrupted worker")
        with self.assertRaises(SystemExit):
            self.send()
        self.strategy.refresh_from_db()
        self.assertTrue(self.strategy.backend_data["bkbase_v4"]["flow_write"]["outcome_unknown"])
        with self.assertRaises(BKBaseFlowOperationPending):
            flow.prepare_controller_update(self.strategy, StrategyStatusChoices.UPDATING)

    def test_old_sender_does_not_clear_new_operation_guard_or_status(self):
        def newer():
            backend = deepcopy(self.strategy.backend_data)
            backend["bkbase_v4"].update(
                operation_id="newer", flow_write={"token": "new-token", "operation_id": "newer"}
            )
            Strategy.objects.filter(pk=self.strategy.pk).update(
                backend_data=backend, status=StrategyStatusChoices.RUNNING
            )

        self.on_write = newer
        try:
            flow.update_or_create_controller(self.controller(), StrategyStatusChoices.UPDATING)
        except (APIRequestError, BKBaseException):
            pass
        self.strategy.refresh_from_db()
        self.assertEqual(self.strategy.status, StrategyStatusChoices.RUNNING)
        self.assertEqual(
            self.strategy.backend_data["bkbase_v4"]["flow_write"], {"token": "new-token", "operation_id": "newer"}
        )

    def retry_graph_from_product(self, *, sql="SELECT 2"):
        """仅替换图构造与队列边界，保留Resource、Service及正式Flow读写。"""
        endpoint = RetryStrategy()
        desired = deepcopy(self.spec)
        desired["nodes"][0]["config"]["sql"] = sql

        def dispatch(_method, strategy_id, _controller_cls, *, bkbase_version):
            self.assertEqual(bkbase_version, "v4")
            strategy = Strategy.objects.get(pk=strategy_id)

            def apply():
                context = get_bkbase_context()
                context["operation_id"] = strategy.backend_data["bkbase_v4"]["operation_id"]
                return flow.apply_rule_flow(context, strategy, desired)

            controller = SimpleNamespace(
                strategy=strategy, _update_or_create_bkbase_flow=apply, check_flow_status=mock.Mock()
            )
            return flow.update_or_create_controller(controller, StrategyStatusChoices.UPDATING)

        with (
            mock.patch.object(endpoint, "ensure_active_scene_binding_or_404"),
            mock.patch("services.web.strategy_v2.resources.get_request_username", return_value="synthetic_operator"),
            mock.patch("services.web.strategy_v2.resources.call_controller", side_effect=dispatch),
        ):
            endpoint.request({"strategy_id": self.strategy.pk})
        self.strategy.refresh_from_db()

    def fail_initial_write(self):
        """先经过真实写入失败路径，验证释放后才能进入用户重试。"""
        with self.assertRaises(BKBaseException):
            flow.update_or_create_controller(self.controller(), StrategyStatusChoices.UPDATING)
        self.strategy.refresh_from_db()
        self.assertEqual(self.strategy.status, StrategyStatusChoices.UPDATE_FAILED)
        self.assertNotIn("flow_write", self.strategy.backend_data["bkbase_v4"])
        self.failure = None

    def test_graph_apply_rejects_failed_flow_instead_of_publishing_desired(self):
        self.fail_initial_write()
        self.remote["status"]["phase"] = "Failed"
        self.remote["metadata"]["annotations"]["task_stopped"] = "false"
        context = get_bkbase_context()
        context["operation_id"] = self.strategy.backend_data["bkbase_v4"]["operation_id"]
        desired = deepcopy(self.spec)
        desired["nodes"][0]["config"]["sql"] = "SELECT 2"
        with self.assertRaises(BKBaseResourceMappingError) as error:
            flow.apply_rule_flow(context, self.strategy, desired)
        self.assertIn("原配置启动", str(error.exception))
        self.strategy.refresh_from_db()
        self.assertIn(self.strategy.status, (StrategyStatusChoices.FAILED, StrategyStatusChoices.UPDATE_FAILED))
        self.assertGreater(self.calls.count("GET"), 0)
        self.assertEqual(self.calls.count("PUT"), 1)
        self.assertEqual(self.strategy.backend_data["bkbase_v4"]["flow"], self.ref)

    def test_product_retry_waits_for_pending_flow_without_new_put(self):
        self.fail_initial_write()
        self.remote["status"]["phase"] = "Pending"
        self.remote["metadata"]["annotations"]["task_stopped"] = "false"
        self.retry_graph_from_product()
        self.assertEqual(self.calls.count("PUT"), 1)
        self.assertEqual(
            self.strategy.backend_data["bkbase_v4"]["pending_spec"]["nodes"][0]["config"]["sql"], "SELECT 2"
        )
        operation_id = self.strategy.backend_data["bkbase_v4"]["operation_id"]
        tasks.check_flow_status.run(
            self.strategy.pk,
            StrategyStatusChoices.RUNNING,
            StrategyStatusChoices.UPDATE_FAILED,
            StrategyStatusChoices.UPDATING,
            operation_id=operation_id,
        )
        self.assertEqual(self.calls.count("PUT"), 1)
        self.requeue.assert_called_once()

    def test_product_retry_applies_graph_when_formal_flow_is_stopped(self):
        self.fail_initial_write()
        self.retry_graph_from_product()
        self.assertEqual(self.calls.count("PUT"), 2)
        self.assertEqual(self.remote["spec"]["nodes"][0]["config"]["sql"], "SELECT 2")
        self.assertNotEqual(self.strategy.backend_data["bkbase_v4"]["operation_id"], "original")

    def test_failed_callback_does_not_automatically_retry_pending_graph(self):
        backend = deepcopy(self.strategy.backend_data)
        backend["bkbase_v4"].update(
            pending_spec=deepcopy(self.spec), requested_action="update", operation="wait_stopped"
        )
        self.strategy.backend_data = backend
        self.strategy.save(update_fields=["backend_data"])
        self.fail_initial_write()
        operation_id = self.strategy.backend_data["bkbase_v4"]["operation_id"]
        self.remote["status"]["phase"] = "Pending"
        self.remote["metadata"]["annotations"]["task_stopped"] = "false"
        tasks.check_flow_status.run(
            self.strategy.pk,
            StrategyStatusChoices.RUNNING,
            StrategyStatusChoices.UPDATE_FAILED,
            StrategyStatusChoices.UPDATING,
            operation_id=operation_id,
        )
        self.strategy.refresh_from_db()
        self.assertEqual(self.calls.count("PUT"), 1)
        self.assertEqual(self.strategy.status, StrategyStatusChoices.UPDATE_FAILED)
        self.requeue.assert_not_called()
