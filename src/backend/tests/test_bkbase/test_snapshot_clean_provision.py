"""通过 Toggle 和定时任务验证新 Source 与 Clean 的接力，正式 SDK 只模拟 HTTP。"""
import json
from copy import deepcopy
from io import StringIO
from unittest import mock

import requests
from bk_resource.exceptions import APIRequestError
from django.conf import settings
from django.core.management.base import CommandError
from django.db import connection
from django.test import SimpleTestCase, TransactionTestCase, override_settings

from api.bk_base_v4.default import BkBaseV4Resource
from apps.exceptions import SnapshotPreparingException
from apps.meta.models import ResourceType, System
from apps.meta.utils.builtin_assets import get_builtin_asset_system_id
from apps.permission.handlers.resource_types import ResourceEnum
from services.web.bkbase import clean, snapshot_clean_provision, source
from services.web.databus import tasks
from services.web.databus.collector.resources import (
    SnapshotStatusResource,
    ToggleJoinDataResource,
)
from services.web.databus.collector.snapshot.join.etl_storage import (
    AssetEtlStorageHandler,
)
from services.web.databus.constants import SnapshotRunningStatus
from services.web.databus.models import Snapshot
from services.web.entry.init.deploy import StrictSystemInit, _asset_diagnosis
from services.web.entry.init.deploy_diagnostics import deploy_command
from tests.base import FastTransactionTestCase


class SnapshotCleanProvisionFixture:
    system_id = "provision_clean"
    resource_type_id = "resource_a"
    raw_data_id = 71

    def setUp(self):
        self.system = System.objects.create(
            system_id=self.system_id,
            instance_id=self.system_id,
            namespace="audit",
            callback_url="https://source.test",
            auth_token="synthetic",
        )
        self.resource_type = ResourceType.objects.create(
            system_id=self.system.system_id,
            resource_type_id=self.resource_type_id,
            unique_id=f"{self.system_id}:{self.resource_type_id}",
            name="resource",
            path="/resources",
        )
        self.resources = {
            "data_a": self.remote({"name": "data_a", "tenant": "default", "namespace": "project_a"}, "DataId", {})
        }
        self.requests = []
        self.on_post_clean = None
        self.on_get_clean = None
        self.timeout_clean = False
        self.persist_lost_clean = False
        self.clean_error = None
        self.enterContext(mock.patch.object(BkBaseV4Resource, "build_header", return_value={}))
        self.enterContext(mock.patch("requests.sessions.Session.request", side_effect=self.transport))
        self.enterContext(mock.patch.object(ToggleJoinDataResource, "pre_check"))
        self.enterContext(
            mock.patch.object(
                AssetEtlStorageHandler,
                "schema_fields",
                new_callable=mock.PropertyMock,
                return_value=[
                    {
                        "field_name": "custom_text",
                        "field_type": "string",
                        "field_alias": "field",
                        "is_dimension": False,
                        "is_key": False,
                        "field_index": 0,
                        "is_json": False,
                        "is_original_json": False,
                        "is_index": False,
                    }
                ],
            )
        )
        self.enterContext(mock.patch("core.lock.CacheLock._init", return_value=True))
        self.enterContext(mock.patch("core.lock.CacheLock.release", return_value=True))
        # 本组验证业务状态转移；真实 Redis 租约由锁专项验证。
        self.enterContext(mock.patch("core.utils.lock.RedisLock.acquire", return_value=True))
        self.enterContext(mock.patch("core.utils.lock.RedisLock.release", return_value=True))

    @staticmethod
    def remote(metadata, kind, spec, *, phase="Ok"):
        return {"kind": kind, "metadata": deepcopy(metadata), "spec": deepcopy(spec), "status": {"phase": phase}}

    def transport(self, method, url, **kwargs):
        self.assertFalse(connection.in_atomic_block, "official HTTP must run outside the DB transaction")
        endpoint = url.rstrip("/").split("/")[-1]
        payload = deepcopy(kwargs.get("json"))
        self.requests.append((method, url, payload))
        status = 200
        if method == "POST":
            kind = {"dataconns": "DataConn", "datasources": "DataSource", "cleans": "Clean"}[endpoint]
            self.assertIsNone(payload["status"])
            name = payload["metadata"]["name"]
            value = self.remote(payload["metadata"], kind, payload["spec"])
            if kind == "DataSource":
                value["metadata"]["labels"] = {"raw_data_id": str(self.raw_data_id)}
                value["spec"]["current_status"] = "Stopped"
                value["spec"]["data_id"] = {
                    "kind": "DataId",
                    "tenant": settings.BKBASE_V4_TENANT,
                    "namespace": "project_a",
                    "name": "data_a",
                }
                value["spec"]["basic_info"]["access_channel"] = "bkbase"
                value["spec"]["report_config"]["server_default"] = None
                value["spec"]["report_config"]["pagination"]["server_default"] = None
            if kind == "Clean":
                if self.on_post_clean:
                    self.on_post_clean()
                value["status"] = {"phase": "Pending", "history_id": 27}
                value["spec"]["current_status"] = "Stopped"
                if self.timeout_clean:
                    if self.persist_lost_clean:
                        self.resources[name] = value
                    raise requests.Timeout("synthetic lost Clean receipt")
            if kind != "Clean" or self.clean_error is None:
                self.resources[name] = value
        elif method == "GET":
            if self.on_get_clean and "/cleans/" in url:
                self.on_get_clean()
            value = deepcopy(self.resources.get(endpoint))
            if "/v4/result_tables/" in url:
                output = next(
                    item
                    for item in self.resources.values()
                    if item["kind"] == "Clean" and item["spec"]["result_table_id"] == endpoint
                )
                value = {
                    "metadata": {
                        "tenant": output["metadata"]["tenant"],
                        "namespace": output["metadata"]["namespace"],
                        "name": "actual_snapshot_rt",
                    },
                    "spec": {"predefiendResultTableId": endpoint},
                    "status": {"related": []},
                }
            if value is None:
                status, value = 404, {}
        else:
            self.fail(f"unexpected write {method} {url}")
        response = requests.Response()
        response.status_code = status
        response.url = url
        response.request = requests.Request(method, url).prepare()
        body = (
            self.clean_error
            if method == "POST" and endpoint == "cleans" and self.clean_error is not None
            else {"result": status == 200, "code": "00", "data": value}
        )
        response._content = json.dumps(body).encode()
        return response

    def snapshot(self):
        return Snapshot.objects.get(
            system_id=self.system.system_id, resource_type_id=self.resource_type.resource_type_id
        )

    def enable(self, *, join_data_type="asset"):
        return ToggleJoinDataResource().request(
            {
                "system_id": self.system.system_id,
                "resource_type_id": self.resource_type.resource_type_id,
                "is_enabled": True,
                "join_data_type": join_data_type,
                "storage_type": ["redis"] if join_data_type == "basic" else ["hdfs", "doris"],
            }
        )

    def prepare(self, *, join_data_type="asset"):
        response = self.enable(join_data_type=join_data_type)
        self.assertEqual(response["status"], SnapshotRunningStatus.PREPARING)
        for _ in range(2):
            tasks.start_snapshot.run()
        self.assertEqual(self.snapshot().bkbase_v4_resources["source_provision"]["stage"], "source_accepted")

    def start(self, *, join_data_type="asset"):
        self.prepare(join_data_type=join_data_type)
        tasks.start_snapshot.run()
        snapshot = self.snapshot()
        self.assertEqual(snapshot.bkbase_data_id, self.raw_data_id)
        self.assertEqual(snapshot.status, SnapshotRunningStatus.PREPARING, snapshot.status_msg)
        self.assertEqual(snapshot.bkbase_v4_resources["source_provision"]["stage"], "ready")
        self.assertFalse(self.clean_posts())

    def clean_posts(self):
        return [payload for method, url, payload in self.requests if method == "POST" and url.endswith("/cleans/")]

    def assert_no_storage_or_source_update(self):
        self.assertFalse(any("/datastorages/" in url for _, url, _ in self.requests))
        self.assertFalse(any(method == "PUT" and "/datasources/" in url for method, url, _ in self.requests))


@override_settings(BUILTIN_ASSET_SYSTEM_ID="audit_builtin")
class SnapshotDiagnosticPresentationTests(SimpleTestCase):
    def test_job_does_not_infer_last_step_from_prior_clean_readiness(self):
        snapshot = Snapshot(
            id=1,
            system_id="audit_builtin",
            resource_type_id=ResourceEnum.RISK.id,
            join_data_type="asset",
            status="failed",
            status_msg="Snapshot storage provisioning observation timed out",
            bkbase_v4_resources={
                "clean_ready": True,
                "source_provision": {
                    "operation_id": "provision-id",
                    "stage": "clean_ready",
                    "clean_poll_count": 60,
                    "clean_step": {"accepted": True},
                },
            },
        )
        detail = _asset_diagnosis(snapshot)
        self.assertNotIn("入库观察超时", detail)
        self.assertNotIn("Clean 回读观察超时", detail)
        self.assertIn("观察超时", detail)
        self.assertIn("60 次", detail)
        self.assertIn("此前已确认 Clean 就绪", detail)
        self.assertIn("实际等待步骤", detail)

    def test_job_does_not_reuse_an_old_rejection_after_retry_was_authorized(self):
        snapshot = Snapshot(
            id=1,
            status="failed",
            bkbase_v4_resources={
                "source_provision": {
                    "operation_id": "provision-id",
                    "stage": "clean_failed",
                    "clean_step": {
                        "accepted": False,
                        "retry_allowed": True,
                        "rejection": {"code": "1500102"},
                    },
                },
            },
        )
        for status, count in (
            ("Snapshot Clean provisioning observation timed out", 60),
            ("Source provision DataId failed", 0),
        ):
            with self.subTest(status=status):
                snapshot.status_msg = status
                snapshot.bkbase_v4_resources["source_provision"]["clean_poll_count"] = count
                detail = _asset_diagnosis(snapshot)
                self.assertNotIn("BKBase 明确拒绝 Clean 创建", detail)
                self.assertIn("观察超时" if count else "快照本地状态 Failed", detail)

    def test_job_only_reports_storage_failure_when_it_caused_the_current_terminal_state(self):
        snapshot = Snapshot(
            id=1,
            status="failed",
            status_msg="Source provision DataId failed",
            bkbase_v4_resources={
                "clean_ready": True,
                "source_provision": {
                    "stage": "clean_ready",
                    "storage_steps": {"doris": {"ref": {"name": "storage_doris"}, "observed": "failed"}},
                },
            },
        )
        self.assertNotIn("DataStorage Ref=storage_doris 回读确认 Failed", _asset_diagnosis(snapshot))
        snapshot.status_msg = "Snapshot doris storage failed"
        self.assertIn("DataStorage Ref=storage_doris 回读确认 Failed", _asset_diagnosis(snapshot))

    def test_worker_does_not_emit_deployment_logs_for_non_builtin_snapshots(self):
        for system_id, resource_type_id, join_data_type in (
            ("user_system", ResourceEnum.RISK.id, "asset"),
            ("audit_builtin", "custom_asset", "asset"),
            ("audit_builtin", ResourceEnum.RISK.id, "basic"),
        ):
            with self.subTest(system_id=system_id, resource_type_id=resource_type_id, join_data_type=join_data_type):
                snapshot = Snapshot(
                    id=1, system_id=system_id, resource_type_id=resource_type_id, join_data_type=join_data_type
                )
                with self.assertNoLogs("app", level="INFO"):
                    snapshot_clean_provision._log_snapshot(snapshot, {"operation_id": "provision-id"}, "测试诊断")


@override_settings(
    BKBASE_API_VERSION="v4", BKBASE_V4_TENANT="default", BKBASE_V4_NAMESPACE="project_a", HIGH_RISK_PORTS=[]
)
class SnapshotCleanProvisionTests(SnapshotCleanProvisionFixture, FastTransactionTestCase):
    def test_malformed_clean_step_marks_snapshot_failed_without_writing(self):
        self.start()
        snapshot = self.snapshot()
        snapshot.bkbase_v4_resources["source_provision"]["clean_step"] = ["invalid"]
        snapshot.save(update_fields=["bkbase_v4_resources"])

        tasks.start_snapshot.run()

        snapshot.refresh_from_db()
        self.assertEqual(snapshot.status, SnapshotRunningStatus.FAILED)
        self.assertEqual(snapshot.bkbase_v4_resources["source_provision"]["clean_step"], ["invalid"])
        self.assertFalse(self.clean_posts())
        self.assert_no_storage_or_source_update()

    @override_settings(BKBASE_V4_NAMESPACE="project_v3_1020", BKBASE_V4_DATA_SOURCE_NAMESPACE="default_47")
    def test_new_intent_writes_source_and_owner_clean_to_data_project(self):
        self.start()
        tasks.start_snapshot.run()
        posts = [(url, payload) for method, url, payload in self.requests if method == "POST"]
        self.assertEqual(len(posts), 3)
        for url, payload in posts:
            self.assertIn("/namespaces/default_47/", url)
            self.assertEqual(payload["metadata"]["namespace"], "default_47")
        self.assertEqual(self.snapshot().bkbase_v4_resources["source_provision"]["namespace"], "default_47")
        posted = posts[-1][1]
        remote = self.resources[posted["metadata"]["name"]]
        remote["status"]["phase"] = "Ok"
        remote["spec"]["current_status"] = "Running"
        tasks.start_snapshot.run()
        self.assertEqual(self.snapshot().bkbase_v4_resources["result_table"]["namespace"], "default_47")

    @override_settings(BKBASE_V4_NAMESPACE="project_v3_1020", BKBASE_V4_DATA_SOURCE_NAMESPACE="default_47")
    def test_new_basic_uses_data_project_and_keeps_native_dataid_ref(self):
        self.start(join_data_type="basic")
        tasks.start_snapshot.run()
        (post,) = self.clean_posts()
        self.assertEqual(post["metadata"]["namespace"], "default_47")
        self.assertEqual(
            post["spec"]["data_id"],
            {"kind": "DataId", "tenant": "default", "namespace": "project_a", "name": "data_a"},
        )

    def test_old_accepted_connection_and_unknown_clean_claim_stay_in_original_project(self):
        self.enable()
        tasks.start_snapshot.run()
        snapshot = self.snapshot()
        operation = snapshot.bkbase_v4_resources["source_provision"]
        self.assertEqual(operation["stage"], "conn_accepted")
        operation.pop("namespace", None)
        snapshot.save(update_fields=["bkbase_v4_resources"])
        with override_settings(BKBASE_V4_NAMESPACE="project_v3_1020", BKBASE_V4_DATA_SOURCE_NAMESPACE="project_a"):
            tasks.start_snapshot.run()
            tasks.start_snapshot.run()
            self.assertEqual(self.snapshot().bkbase_v4_resources["data_source"]["namespace"], "project_a")
            self.timeout_clean = self.persist_lost_clean = True
            tasks.start_snapshot.run()
        snapshot = self.snapshot()
        operation = snapshot.bkbase_v4_resources["source_provision"]
        self.assertIsNone(operation["clean_step"]["accepted"])
        operation.pop("namespace")
        snapshot.save(update_fields=["bkbase_v4_resources"])
        before = len(self.requests)
        with override_settings(BKBASE_V4_NAMESPACE="project_v3_1020", BKBASE_V4_DATA_SOURCE_NAMESPACE="default_47"):
            self.timeout_clean = False
            tasks.start_snapshot.run()
        posts = [(url, payload) for method, url, payload in self.requests if method == "POST"]
        self.assertEqual(len(posts), 3)
        self.assertTrue(all("/namespaces/project_a/" in url for url, _ in posts))
        operation = self.snapshot().bkbase_v4_resources["source_provision"]
        self.assertEqual(operation["clean_step"]["ref"]["namespace"], "project_a")
        self.assertTrue(
            any(method == "GET" and "/namespaces/project_a/cleans/" in url for method, url, _ in self.requests[before:])
        )
        self.assertEqual(self.snapshot().status, SnapshotRunningStatus.PREPARING)

    def test_latest_clean_history_can_change_when_the_declared_revision_becomes_running(self):
        self.start()
        tasks.start_snapshot.run()
        (post,) = self.clean_posts()
        remote = self.resources[post["metadata"]["name"]]
        remote["status"].update(phase="Ok", history_id=28)
        remote["spec"]["current_status"] = "Running"
        tasks.start_snapshot.run()
        snapshot = self.snapshot()
        self.assertTrue(snapshot.bkbase_v4_resources.get("clean_ready"), snapshot.status_msg)
        self.assertEqual(snapshot.bkbase_table_id, post["spec"]["result_table_id"])
        self.assertEqual(snapshot.bkbase_v4_resources["source_provision"]["clean_step"]["history_id"], 27)
        self.assertEqual(len(self.clean_posts()), 1)
        self.assert_no_storage_or_source_update()

    def test_changed_revision_is_not_confirmed_even_when_new_history_is_running(self):
        self.start()
        tasks.start_snapshot.run()
        (post,) = self.clean_posts()
        remote = self.resources[post["metadata"]["name"]]
        remote["status"].update(phase="Ok", history_id=28)
        remote["spec"].update(current_status="Running", deploy_revision=post["spec"]["deploy_revision"] + 1)
        tasks.start_snapshot.run()
        self.assertEqual(self.snapshot().status, SnapshotRunningStatus.FAILED)
        self.assertFalse(self.snapshot().bkbase_v4_resources.get("clean_ready"))
        self.assertEqual(len(self.clean_posts()), 1)
        self.assert_no_storage_or_source_update()

    def test_new_local_operation_cannot_be_bound_by_an_old_running_history_response(self):
        self.start()
        tasks.start_snapshot.run()
        (post,) = self.clean_posts()
        remote = self.resources[post["metadata"]["name"]]
        remote["status"].update(phase="Ok", history_id=28)
        remote["spec"]["current_status"] = "Running"

        def replace_operation():
            snapshot = self.snapshot()
            snapshot.bkbase_v4_resources["source_provision"]["operation_id"] = "new_local_operation"
            snapshot.save(update_fields=["bkbase_v4_resources"])

        self.on_get_clean = replace_operation
        tasks.start_snapshot.run()
        snapshot = self.snapshot()
        self.assertEqual(snapshot.bkbase_v4_resources["source_provision"]["operation_id"], "new_local_operation")
        self.assertFalse(snapshot.bkbase_v4_resources.get("clean_ready"))
        self.assertEqual(len(self.clean_posts()), 1)
        self.assert_no_storage_or_source_update()

    def test_accepted_legacy_list_source_keeps_its_clean_pair_after_new_default_changes(self):
        builder = source.build_pull_report_config

        def legacy_report(*args, **kwargs):
            report = builder(*args, **kwargs)
            report["data_path"] = ".data.results"
            return report

        with mock.patch.object(source, "build_pull_report_config", side_effect=legacy_report):
            self.prepare()
        tasks.start_snapshot.run()
        self.assertEqual(self.snapshot().bkbase_v4_resources["source_provision"]["stage"], "ready")
        tasks.start_snapshot.run()
        [posted] = self.clean_posts()
        self.assertEqual(len([r for r in posted["spec"]["rules"] if r["operator"]["type"] == "json_de"]), 1)
        self.assertFalse(any(method == "PUT" and "/datasources/" in url for method, url, _ in self.requests))

    def test_source_shape_drift_after_clean_claim_does_not_reinterpret_saved_plan(self):
        self.start()
        tasks.start_snapshot.run()
        [posted] = self.clean_posts()
        snapshot = self.snapshot()
        source_ref = snapshot.bkbase_v4_resources["data_source"]
        self.resources[source_ref["name"]]["spec"]["report_config"]["data_path"] = ".data.results"
        remote = self.resources[posted["metadata"]["name"]]
        remote["status"]["phase"] = "Ok"
        remote["spec"]["current_status"] = "Running"
        tasks.start_snapshot.run()
        self.assertFalse(self.snapshot().bkbase_v4_resources.get("clean_ready"))
        self.assertIn("input shape", self.snapshot().status_msg)
        self.assertEqual(len(self.clean_posts()), 1)
        self.assert_no_storage_or_source_update()

    def test_asset_clean_resolves_and_persists_ref_but_keeps_source_stopped_until_storage_is_provisioned(self):
        self.start()

        def inspect_claim():
            operation = self.snapshot().bkbase_v4_resources["source_provision"]
            self.assertIsNone(operation["clean_step"]["accepted"])
            tasks.start_snapshot.run()
            self.assertEqual(len(self.clean_posts()), 1)

        self.on_post_clean = inspect_claim
        tasks.start_snapshot.run()
        (post,) = self.clean_posts()
        spec = post["spec"]
        self.assertEqual(spec["raw_data_id"], 71)
        self.assertEqual(spec["result_table_source"], "new")
        self.assertEqual(post["metadata"]["name"], f"c_{spec['result_table_id']}")
        self.assertEqual(spec["desired_status"], "Running")
        self.assertEqual(spec["config_revision"], spec["deploy_revision"])
        self.assertTrue(spec["rules"])
        self.assertEqual(len([r for r in spec["rules"] if r["operator"]["type"] == "json_de"]), 2)
        self.assertEqual(self.snapshot().status, SnapshotRunningStatus.PREPARING)
        tasks.start_snapshot.run()
        self.assertEqual(self.snapshot().status, SnapshotRunningStatus.PREPARING)
        remote = self.resources[post["metadata"]["name"]]
        remote["status"]["phase"] = "Ok"
        remote["spec"]["current_status"] = "Running"
        tasks.start_snapshot.run()
        snapshot = self.snapshot()
        self.assertEqual(snapshot.status, SnapshotRunningStatus.PREPARING, snapshot.status_msg)
        self.assertEqual(snapshot.bkbase_table_id, spec["result_table_id"])
        self.assertTrue(snapshot.bkbase_v4_resources["clean_ready"])
        self.assertEqual(snapshot.bkbase_v4_resources["result_table_id"], spec["result_table_id"])
        self.assertEqual(
            snapshot.bkbase_v4_resources["result_table"],
            {"kind": "ResultTable", "tenant": "default", "namespace": "project_a", "name": "actual_snapshot_rt"},
        )
        self.assertTrue(any("/v4/result_tables/" in url for _, url, _ in self.requests))
        self.assertEqual(len(self.clean_posts()), 1)
        self.assert_no_storage_or_source_update()

    def test_lost_clean_response_then_not_found_is_never_reposted(self):
        self.start(join_data_type="basic")
        self.timeout_clean = True
        tasks.start_snapshot.run()
        (post,) = self.clean_posts()
        self.assertEqual(post["metadata"]["name"], f"c_{post['spec']['result_table_id']}")
        self.timeout_clean = False
        tasks.start_snapshot.run()
        tasks.start_snapshot.run()
        self.assertEqual(len(self.clean_posts()), 1)
        self.assertIsNone(self.snapshot().bkbase_v4_resources["source_provision"]["clean_step"]["accepted"])
        self.assert_no_storage_or_source_update()

    def test_pre_activation_clean_without_status_keeps_observing_without_posting(self):
        self.start()
        tasks.start_snapshot.run()
        (post,) = self.clean_posts()
        remote = self.resources[post["metadata"]["name"]]
        remote["status"]["phase"] = "Ok"
        remote["spec"]["current_status"] = "Running"
        tasks.start_snapshot.run()
        self.assertTrue(self.snapshot().bkbase_v4_resources["clean_ready"])
        remote.pop("status")

        tasks.start_snapshot.run()

        snapshot = self.snapshot()
        self.assertEqual(snapshot.status, SnapshotRunningStatus.PREPARING, snapshot.status_msg)
        self.assertEqual(snapshot.bkbase_v4_resources["source_provision"]["clean_poll_count"], 1)
        self.assertEqual(len(self.clean_posts()), 1)
        self.assert_no_storage_or_source_update()

    def test_explicit_clean_rejection_is_visible_in_snapshot_status_without_reposting(self):
        self.start()
        reason = "err=新建结果表的 Clean 资源名必须是 c_47_scene"
        self.clean_error = {
            "result": False,
            "code": "1500102",
            "message": "参数错误",
            "data": {"unrelated": "must not be exposed"},
            "messages": {"details": [{"key": "error_detail", "value": reason + "; token=synthetic_secret"}]},
        }
        with self.assertLogs("app", level="INFO") as emitted:
            tasks.start_snapshot.run()
        snapshot = self.snapshot()
        self.assertEqual(snapshot.status, SnapshotRunningStatus.FAILED)
        self.assertIn("[1500102]", snapshot.status_msg)
        self.assertIn(reason, snapshot.status_msg)
        self.assertNotIn("synthetic_secret", snapshot.status_msg)
        self.assertNotIn("must not be exposed", snapshot.status_msg)
        step = snapshot.bkbase_v4_resources["source_provision"]["clean_step"]
        self.assertIs(step["accepted"], False)
        self.assertNotIn("[SnapshotProvision]", "\n".join(emitted.output))
        result = SnapshotStatusResource().request(
            {"system_id": self.system.system_id, "resource_type_ids": self.resource_type.resource_type_id}
        )
        self.assertEqual(result[self.resource_type.resource_type_id]["status_msg"], snapshot.status_msg)
        tasks.start_snapshot.run()
        self.assertEqual(len(self.clean_posts()), 1)
        self.assert_no_storage_or_source_update()

    def test_unrecognized_clean_error_keeps_the_original_claim_unknown(self):
        self.start()
        self.clean_error = {
            "result": False,
            "code": "1500111",
            "message": "持久化失败",
            "data": None,
            "messages": {"details": [{"key": "error_detail", "value": "synthetic ambiguous persistence"}]},
        }
        tasks.start_snapshot.run()
        self.clean_error = None
        tasks.start_snapshot.run()
        snapshot = self.snapshot()
        self.assertEqual(snapshot.status, SnapshotRunningStatus.PREPARING)
        self.assertIsNone(snapshot.bkbase_v4_resources["source_provision"]["clean_step"]["accepted"])
        self.assertEqual(len(self.clean_posts()), 1)

    def test_confirmed_rejection_without_details_still_stops_waiting(self):
        self.start(join_data_type="basic")
        self.clean_error = {"result": False, "code": 1500105, "message": "untrusted raw text", "data": None}
        tasks.start_snapshot.run()
        snapshot = self.snapshot()
        self.assertEqual(snapshot.status, SnapshotRunningStatus.FAILED)
        self.assertIn("[1500105]", snapshot.status_msg)
        self.assertIn("请求路径与资源不匹配", snapshot.status_msg)
        self.assertNotIn("untrusted raw text", snapshot.status_msg)
        self.assert_no_storage_or_source_update()

    def test_enable_retries_confirmed_clean_rejection_once_on_the_same_ref(self):
        self.start()
        self.clean_error = {"result": False, "code": "1500105", "data": None}
        tasks.start_snapshot.run()
        (original,) = self.clean_posts()
        self.clean_error = None
        requests_before_enable = list(self.requests)

        response = self.enable()

        self.assertEqual(response["status"], SnapshotRunningStatus.PREPARING)
        self.assertEqual(self.requests, requests_before_enable)
        self.assertEqual(self.clean_posts(), [original])
        with self.assertRaises(SnapshotPreparingException):
            self.enable()
        tasks.start_snapshot.run()
        self.assertEqual(self.clean_posts(), [original, original])
        step = self.snapshot().bkbase_v4_resources["source_provision"]["clean_step"]
        self.assertIs(step["accepted"], True)
        self.assertNotIn("rejection", step)
        self.assertNotIn("retry_allowed", step)
        tasks.start_snapshot.run()
        self.assertEqual(len(self.clean_posts()), 2)

    def test_enable_cannot_repost_or_adopt_an_existing_rejected_clean_ref(self):
        self.start()
        self.clean_error = {"result": False, "code": "1500105", "data": None}
        tasks.start_snapshot.run()
        (original,) = self.clean_posts()
        name = original["metadata"]["name"]
        self.resources[name] = self.remote(original["metadata"], "Clean", original["spec"])

        self.enable()
        tasks.start_snapshot.run()

        snapshot = self.snapshot()
        self.assertEqual(snapshot.status, SnapshotRunningStatus.FAILED)
        self.assertIn("Clean exists", snapshot.status_msg)
        self.assertFalse(snapshot.bkbase_v4_resources["source_provision"]["clean_step"]["accepted"])
        self.assertNotIn("clean", snapshot.bkbase_v4_resources)
        self.assertEqual(self.clean_posts(), [original])

    def test_retry_timeout_consumes_the_intent_and_only_observes(self):
        self.start()
        self.clean_error = {"result": False, "code": "1500105", "data": None}
        tasks.start_snapshot.run()
        (original,) = self.clean_posts()
        self.clean_error = None
        self.timeout_clean = True

        self.enable()
        tasks.start_snapshot.run()
        tasks.start_snapshot.run()

        step = self.snapshot().bkbase_v4_resources["source_provision"]["clean_step"]
        self.assertIsNone(step["accepted"])
        self.assertNotIn("retry_allowed", step)
        self.assertNotIn("rejection", step)
        self.assertEqual(self.clean_posts(), [original, original])

    def test_enable_observes_old_unknown_clean_without_reposting(self):
        self.start()
        self.timeout_clean = True
        tasks.start_snapshot.run()
        with mock.patch("services.web.bkbase.snapshot_clean_provision.BKBASE_V4_MAX_POLLS", 1):
            tasks.start_snapshot.run()
        snapshot = self.snapshot()
        self.assertEqual(snapshot.bkbase_v4_resources["source_provision"]["stage"], "clean_unknown")
        step = snapshot.bkbase_v4_resources["source_provision"]["clean_step"]
        step["ref"]["name"] = "c_legacy_unknown"
        snapshot.save(update_fields=["bkbase_v4_resources"])
        self.timeout_clean = False

        self.enable()
        tasks.start_snapshot.run()

        operation = self.snapshot().bkbase_v4_resources["source_provision"]
        self.assertIsNone(operation["clean_step"]["accepted"])
        self.assertEqual(operation["clean_step"]["ref"]["name"], "c_legacy_unknown")
        self.assertEqual(len(self.clean_posts()), 1)

    def test_legacy_clean_claim_keeps_its_original_ref(self):
        self.start()
        self.timeout_clean = self.persist_lost_clean = True
        tasks.start_snapshot.run()
        (post,) = self.clean_posts()
        old_name = "c_Snapshot_legacy_fixture"
        remote = self.resources.pop(post["metadata"]["name"])
        remote["metadata"]["name"] = old_name
        remote["status"]["phase"] = "Ok"
        remote["spec"]["current_status"] = "Running"
        self.resources[old_name] = remote
        snapshot = self.snapshot()
        snapshot.bkbase_v4_resources["source_provision"]["clean_step"]["ref"]["name"] = old_name
        snapshot.save(update_fields=["bkbase_v4_resources"])
        tasks.start_snapshot.run()
        self.assertEqual(self.snapshot().bkbase_v4_resources["clean"]["name"], old_name)
        self.assertEqual(len(self.clean_posts()), 1)

    def test_lost_receipt_can_be_confirmed_by_exact_new_running_clean_get(self):
        self.start(join_data_type="basic")
        self.timeout_clean = self.persist_lost_clean = True
        tasks.start_snapshot.run()
        (post,) = self.clean_posts()
        remote = self.resources[post["metadata"]["name"]]
        remote["status"]["phase"] = "Ok"
        remote["spec"]["current_status"] = "Running"
        tasks.start_snapshot.run()
        self.assertTrue(self.snapshot().bkbase_v4_resources["clean_ready"])
        self.assertEqual(len(self.clean_posts()), 1)
        self.assert_no_storage_or_source_update()

    def test_lookup_failure_keeps_source_stopped_and_does_not_attach_ref(self):
        self.start()
        tasks.start_snapshot.run()
        (post,) = self.clean_posts()
        remote = self.resources[post["metadata"]["name"]]
        remote["status"]["phase"] = "Ok"
        remote["spec"]["current_status"] = "Running"
        error = APIRequestError(module_name="bkbase_v4", url="/v4/result_tables/", result="synthetic lookup failure")
        with mock.patch.object(clean.api.bk_base_v4, "result_table_info", side_effect=error):
            tasks.start_snapshot.run()
        snapshot = self.snapshot()
        self.assertEqual(snapshot.status, SnapshotRunningStatus.PREPARING)
        self.assertNotIn("result_table", snapshot.bkbase_v4_resources)
        self.assertFalse(snapshot.bkbase_v4_resources.get("clean_ready"))
        self.assertEqual(len(self.clean_posts()), 1)
        self.assert_no_storage_or_source_update()

    def test_cross_tenant_lookup_cannot_confirm_clean_ready_or_activate_source(self):
        self.start()
        tasks.start_snapshot.run()
        (post,) = self.clean_posts()
        remote = self.resources[post["metadata"]["name"]]
        remote["status"]["phase"] = "Ok"
        remote["status"]["history_id"] = 28
        remote["spec"]["current_status"] = "Running"
        with mock.patch.object(
            clean.api.bk_base_v4,
            "result_table_info",
            return_value={
                "metadata": {"tenant": "another_tenant", "namespace": "project_a", "name": "actual_snapshot_rt"},
                "spec": {"predefiendResultTableId": post["spec"]["result_table_id"]},
            },
        ):
            tasks.start_snapshot.run()
        snapshot = self.snapshot()
        self.assertEqual(snapshot.status, SnapshotRunningStatus.FAILED)
        self.assertNotIn("result_table", snapshot.bkbase_v4_resources)
        self.assertFalse(snapshot.bkbase_v4_resources.get("clean_ready"))
        self.assertEqual(len(self.clean_posts()), 1)
        self.assert_no_storage_or_source_update()

    def test_failed_clean_is_reported_without_binding_or_repost(self):
        self.start()
        tasks.start_snapshot.run()
        (post,) = self.clean_posts()
        self.resources[post["metadata"]["name"]]["status"].update(phase="Failed", history_id=28)
        tasks.start_snapshot.run()
        tasks.start_snapshot.run()
        snapshot = self.snapshot()
        self.assertEqual(snapshot.status, SnapshotRunningStatus.FAILED)
        self.assertEqual(snapshot.status_msg, "Snapshot Clean failed")
        self.assertNotIn("clean", snapshot.bkbase_v4_resources)
        self.assertEqual(len(self.clean_posts()), 1)
        self.assert_no_storage_or_source_update()

    def test_local_config_change_between_clean_lookup_and_claim_prevents_post(self):
        self.start()
        snapshot_id = self.snapshot().pk
        self.on_get_clean = lambda: Snapshot.objects.filter(pk=snapshot_id).update(custom_config={"new": "local"})
        tasks.start_snapshot.run()
        snapshot = self.snapshot()
        self.assertEqual(snapshot.status, SnapshotRunningStatus.FAILED)
        self.assertEqual(snapshot.custom_config, {"new": "local"})
        self.assertFalse(self.clean_posts())
        self.assert_no_storage_or_source_update()

    def test_source_data_id_drift_prevents_any_clean_request(self):
        self.start()
        source_ref = self.snapshot().bkbase_v4_resources["data_source"]
        self.resources[source_ref["name"]]["spec"]["data_id"]["name"] = "changed"
        tasks.start_snapshot.run()
        self.assertEqual(self.snapshot().status, SnapshotRunningStatus.FAILED)
        self.assertFalse(any("/cleans/" in url for _, url, _ in self.requests))
        self.assert_no_storage_or_source_update()

    def test_stopped_source_path_drift_before_ready_is_rejected(self):
        self.prepare()
        binding = self.snapshot().bkbase_v4_resources
        ref = binding["data_source"]
        self.resources[ref["name"]]["spec"]["report_config"]["path"] = "/changed"

        tasks.start_snapshot.run()
        tasks.start_snapshot.run()

        snapshot = self.snapshot()
        self.assertEqual(snapshot.status, SnapshotRunningStatus.FAILED)
        self.assertIn("PULL report configuration drifted", snapshot.status_msg)
        self.assertIsNone(snapshot.bkbase_data_id)
        self.assertEqual(snapshot.bkbase_v4_resources["data_source"], ref)
        self.assertFalse(any("/cleans/" in url for _, url, _ in self.requests))
        self.assert_no_storage_or_source_update()

    def test_ready_source_path_drift_prevents_clean_claim(self):
        self.start()
        ref = self.snapshot().bkbase_v4_resources["data_source"]
        self.resources[ref["name"]]["spec"]["report_config"]["path"] = "/changed"

        tasks.start_snapshot.run()

        snapshot = self.snapshot()
        self.assertEqual(snapshot.status, SnapshotRunningStatus.FAILED)
        self.assertIn("PULL report configuration drifted", snapshot.status_msg)
        self.assertNotIn("clean_step", snapshot.bkbase_v4_resources["source_provision"])
        self.assertFalse(any("/cleans/" in url for _, url, _ in self.requests))
        self.assert_no_storage_or_source_update()

    def test_source_body_drift_after_clean_post_prevents_ready(self):
        self.start()
        tasks.start_snapshot.run()
        (post,) = self.clean_posts()
        remote = self.resources[post["metadata"]["name"]]
        remote["status"]["phase"] = "Ok"
        remote["spec"]["current_status"] = "Running"
        ref = self.snapshot().bkbase_v4_resources["data_source"]
        self.resources[ref["name"]]["spec"]["report_config"]["body"] = '{"changed": true}'

        tasks.start_snapshot.run()
        tasks.start_snapshot.run()

        snapshot = self.snapshot()
        self.assertEqual(snapshot.status, SnapshotRunningStatus.FAILED)
        self.assertIn("PULL report configuration drifted", snapshot.status_msg)
        self.assertNotIn("clean_ready", snapshot.bkbase_v4_resources)
        self.assertEqual(len(self.clean_posts()), 1)
        self.assert_no_storage_or_source_update()


@override_settings(
    BKBASE_API_VERSION="v4", BKBASE_V4_TENANT="default", BKBASE_V4_NAMESPACE="project_a", HIGH_RISK_PORTS=[]
)
class SnapshotDeployDiagnosisTests(SnapshotCleanProvisionFixture, TransactionTestCase):
    reset_sequences = True
    resource_type_id = ResourceEnum.RISK.id
    raw_data_id = 524293

    def setUp(self):
        self.system_id = get_builtin_asset_system_id()
        super().setUp()

    def test_enable_resumes_failed_before_first_clean_on_the_original_source(self):
        self.start()
        snapshot = self.snapshot()
        original = deepcopy(snapshot.bkbase_v4_resources)
        data_ref = original["data_id"]
        self.resources[data_ref["name"]]["status"]["phase"] = "Pending"
        with mock.patch("services.web.bkbase.snapshot_clean_provision.BKBASE_V4_MAX_POLLS", 1):
            tasks.start_snapshot.run()
        failed = self.snapshot()
        self.assertEqual(failed.status, SnapshotRunningStatus.FAILED)
        self.assertEqual(failed.bkbase_v4_resources["source_provision"]["stage"], "clean_failed")
        self.assertFalse(self.clean_posts())

        self.resources[data_ref["name"]]["status"]["phase"] = "Ok"
        before_retry = len(self.requests)
        self.assertEqual(self.enable()["status"], SnapshotRunningStatus.PREPARING)
        self.assertEqual(len(self.requests), before_retry)
        tasks.start_snapshot.run()
        tasks.start_snapshot.run()

        resumed = self.snapshot().bkbase_v4_resources
        self.assertEqual(resumed["data_source"], original["data_source"])
        self.assertEqual(resumed["data_id"], original["data_id"])
        self.assertEqual(resumed["source_provision"]["operation_id"], original["source_provision"]["operation_id"])
        self.assertEqual(len(self.clean_posts()), 1)
        self.assertFalse(
            any(method == "POST" and "/datasources/" in url for method, url, _ in self.requests[before_retry:])
        )

    def test_worker_reports_curated_rejection_for_builtin_asset(self):
        self.start()
        self.clean_error = {
            "result": False,
            "code": "1500102",
            "data": {"unrelated": "must not be exposed"},
            "messages": {"details": [{"key": "error_detail", "value": "token=synthetic_secret"}]},
        }
        with self.assertLogs("app", level="INFO") as emitted:
            tasks.start_snapshot.run()
        snapshot = self.snapshot()
        diagnosis = "\n".join(line for line in emitted.output if "[SnapshotProvision]" in line)
        self.assertIn(f"snapshot_id={snapshot.pk}", diagnosis)
        self.assertIn("BKBase 明确拒绝 Clean 创建", diagnosis)
        self.assertIn("HTTP 200", diagnosis)
        self.assertIn("1500102", diagnosis)
        self.assertIn("参数错误", diagnosis)
        self.assertNotIn("synthetic_secret", diagnosis)
        self.assertNotIn("must not be exposed", diagnosis)

    def test_failed_precheck_names_last_step_and_unrecorded_clean_submit_in_job_and_worker(self):
        self.start()
        snapshot = self.snapshot()
        self.assertEqual(snapshot.pk, 1)
        data_ref = snapshot.bkbase_v4_resources["data_id"]
        self.resources[data_ref["name"]]["status"]["phase"] = "Pending"
        snapshot.bkbase_v4_resources["source_provision"]["clean_poll_count"] = 58
        snapshot.save(update_fields=["bkbase_v4_resources"])

        with self.assertLogs("app", level="INFO") as emitted:
            tasks.start_snapshot.run()
            tasks.start_snapshot.run()
        snapshot.refresh_from_db()
        operation = snapshot.bkbase_v4_resources["source_provision"]
        self.assertEqual(operation["stage"], "clean_failed")
        self.assertEqual(operation["clean_poll_count"], 60)
        self.assertNotIn("clean_step", operation)
        self.assertEqual(snapshot.status, SnapshotRunningStatus.FAILED)
        self.assertEqual(snapshot.status_msg, "Snapshot Clean provisioning observation timed out")
        self.assertFalse(self.clean_posts())
        self.assert_no_storage_or_source_update()

        stdout = StringIO()
        request_count = len(self.requests)
        with self.assertRaises(CommandError), deploy_command(stdout, "deploy_init", "测试"):
            StrictSystemInit.assets_pending()
        self.assertEqual(len(self.requests), request_count)
        self.assertIn("[InitAsset] Failed", stdout.getvalue())
        worker = [line for line in emitted.output if "[SnapshotProvision]" in line]
        self.assertEqual(len(worker), 1)
        for output in (stdout.getvalue(), worker[0]):
            self.assertIn("snapshot_id=1", output)
            self.assertIn(f"operation_id={operation['operation_id']}", output)
            self.assertIn("raw_data_id=524293", output)
            self.assertIn("前置观察超时", output)
            self.assertIn("60 次", output)
            self.assertIn("未记录 Clean 提交", output)
            self.assertNotIn("BKBase 明确拒绝", output)

    def test_job_and_worker_distinguish_clean_receipt_from_running(self):
        self.start()
        with self.assertLogs("app", level="INFO") as emitted:
            tasks.start_snapshot.run()
            for _ in range(3):
                tasks.start_snapshot.run()
        snapshot = self.snapshot()
        pending = StrictSystemInit.assets_pending()["asset risk"]
        self.assertIn(f"snapshot_id={snapshot.pk}", pending)
        self.assertIn("Clean 已受理", pending)
        self.assertIn("等待回读", pending)
        (post,) = self.clean_posts()
        self.assertIn(post["metadata"]["name"], pending)
        worker = [line for line in emitted.output if "[SnapshotProvision]" in line]
        self.assertEqual(sum("Clean 已受理" in line for line in worker), 1)
        self.assertEqual(sum("第 1 次观察" in line for line in worker), 1)
        self.assertFalse(any("Clean 已确认就绪" in line for line in worker))
        self.assertFalse(snapshot.bkbase_v4_resources.get("clean_ready"))
        self.assertEqual(snapshot.status, SnapshotRunningStatus.PREPARING)
        self.assert_no_storage_or_source_update()
