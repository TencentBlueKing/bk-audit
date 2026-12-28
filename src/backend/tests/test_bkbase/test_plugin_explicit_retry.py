"""真实编排与资源服务只重试锁内确认失败的步骤。"""
from contextlib import contextmanager
from copy import deepcopy
from types import SimpleNamespace
from unittest import mock

from bk_resource.exceptions import APIRequestError
from django.test import SimpleTestCase, override_settings

from api.bk_base_v4.default import InitDeadlineBeforeSend
from services.web.bkbase import clean, storage
from services.web.bkbase.constants import CleanRole, TaskState
from services.web.databus import tasks
from services.web.databus.collector_plugin import resources as plugin_resources
from services.web.databus.constants import PluginSceneChoices


@override_settings(BKBASE_API_VERSION="v4", BKBASE_V4_TENANT="tenant_a", BKBASE_V4_NAMESPACE="audit")
class PluginExplicitRetryTests(SimpleTestCase):
    def setUp(self):
        self.clean_ref = self.ref("Clean", "plugin_a")
        self.data_ref = self.ref("DataId", "data")
        self.rt = self.ref("ResultTable", "rt")
        self.plugin = SimpleNamespace(
            pk=1,
            collector_plugin_id=1,
            namespace="audit",
            plugin_scene=PluginSceneChoices.COLLECTOR,
            has_storage=False,
            has_replica_storage=False,
            save=mock.Mock(),
            bkbase_v4_resources={
                "blocked": True,
                "ready": False,
                "message": "original failure",
                "clean": self.clean_ref,
                "data_id": self.data_ref,
                "clean_role": CleanRole.OWNER,
                "result_table_id": "7_input",
                "result_table": self.rt,
            },
        )
        self.params = {"raw_data_id": 11, "json_config": {}}
        self.remote = {
            "clean": self.resource(
                self.clean_ref,
                {
                    "data_id": self.data_ref,
                    "raw_data_id": 11,
                    "result_table_id": "7_input",
                    "result_table_source": "new",
                    "rules": [],
                    "filter_rules": [],
                    "desired_status": "Running",
                    "current_status": "Running",
                    "config_revision": 9999999999999,
                    "deploy_revision": 9999999999999,
                },
            )
        }
        self.storage_params = {
            "main": {"storage_type": "es", "storage_cluster": "es_a"},
            "replica": {"storage_type": "doris", "storage_cluster": "doris_a"},
        }
        self.allowed_locked = set()
        self.writes = []
        self.enterContext(mock.patch.object(clean, "resource_lock", side_effect=self.lock))
        self.enterContext(mock.patch.object(storage, "resource_lock", side_effect=self.lock))
        self.enterContext(mock.patch.object(clean, "update_owner_binding", side_effect=self.save_binding))
        self.enterContext(mock.patch.object(storage, "update_owner_binding", side_effect=self.save_binding))
        self.verify_rt = self.enterContext(mock.patch.object(clean, "_verified_result_table_ref", return_value=self.rt))
        self.enterContext(
            mock.patch.object(
                clean,
                "build_clean_spec",
                return_value={
                    key: value
                    for key, value in self.remote["clean"]["spec"].items()
                    if key not in ("desired_status", "current_status", "config_revision", "deploy_revision")
                },
            )
        )
        self.enterContext(
            mock.patch.object(
                storage,
                "resolve_storage_cluster",
                side_effect=lambda *a, storage_type, **kw: self.ref(
                    "ElasticSearch" if storage_type == "es" else "Doris", storage_type
                ),
            )
        )
        for purpose, params in self.storage_params.items():
            cluster = self.ref("ElasticSearch" if purpose == "main" else "Doris", params["storage_type"])
            ref = self.ref("DataStorage", purpose)
            config = {"tableInfo": {"source": self.rt, "storage": cluster}}
            self.remote[purpose] = self.resource(ref, config)
        self.enterContext(
            mock.patch.object(
                storage, "storage_ref", side_effect=lambda *a, purpose, **kw: self.ref("DataStorage", purpose)
            )
        )
        self.storage_config = self.enterContext(
            mock.patch.object(storage, "convert_storage_config", return_value={"tableInfo": {}})
        )
        self.enterContext(
            mock.patch.object(clean.api.bk_base_v4, "clean_get", side_effect=lambda **kw: self.get("clean"))
        )
        self.enterContext(
            mock.patch.object(storage.api.bk_base_v4, "data_storage_get", side_effect=lambda **kw: self.get(kw["name"]))
        )
        self.clean_put = self.enterContext(
            mock.patch.object(clean.api.bk_base_v4, "clean_update", side_effect=lambda **kw: self.put("clean", kw))
        )
        self.storage_put = self.enterContext(
            mock.patch.object(
                storage.api.bk_base_v4, "data_storage_update", side_effect=lambda **kw: self.put(kw["name"], kw)
            )
        )
        self.handler = SimpleNamespace(
            plugin=self.plugin,
            build_clean_config=lambda: self.params,
            build_storage_config=lambda: tuple(self.storage_params.values()),
        )

    @staticmethod
    def ref(kind, name):
        return {"kind": kind, "tenant": "tenant_a", "namespace": "audit", "name": name}

    @staticmethod
    def resource(ref, spec):
        return {
            "kind": ref["kind"],
            "metadata": {k: v for k, v in ref.items() if k != "kind"},
            "spec": spec,
            "status": {"phase": "Ok", "message": "running"},
        }

    def save_binding(self, plugin, patch, *, remove=()):
        plugin.bkbase_v4_resources.update(deepcopy(patch))
        for key in remove:
            plugin.bkbase_v4_resources.pop(key, None)

    def lock(self, context, ref):
        @contextmanager
        def locked():
            name = "clean" if ref["kind"] == "Clean" else ref["name"]
            self.allowed_locked.add(name)
            try:
                yield
            finally:
                self.allowed_locked.remove(name)

        return locked()

    def get(self, step):
        self.assertIn(step, self.allowed_locked)
        return deepcopy(self.remote[step])

    def put(self, step, payload):
        self.assertIn(step, self.allowed_locked)
        self.assertEqual(self.remote[step]["status"]["phase"], "Failed")
        self.writes.append(step)
        self.remote[step].update(spec=deepcopy(payload["spec"]), status={"phase": "Pending"})
        return deepcopy(self.remote[step])

    def phase(self, step, phase, message=""):
        self.remote[step]["status"] = {"phase": phase, "message": message}

    def test_explicit_retry_flows_from_failed_clean_through_both_storages_once(self):
        for step in self.remote:
            self.phase(step, "Failed", "old failure")
        clean.reset_plugin_operation(self.plugin)
        clean.configure_plugin(self.handler)
        self.assertEqual(self.writes, ["clean"])
        self.assertEqual(self.clean_put.call_args.kwargs["spec"]["config_revision"], 10000000000000)
        self.assertEqual(self.clean_put.call_args.kwargs["spec"]["deploy_revision"], 10000000000000)
        clean.configure_plugin(self.handler)
        self.assertEqual(self.writes, ["clean"])
        self.phase("clean", "Ok")
        clean.configure_plugin(self.handler)
        self.assertEqual(self.writes, ["clean", "main", "replica"])
        clean.configure_plugin(self.handler)
        self.assertEqual(self.writes, ["clean", "main", "replica"])
        for step in ("main", "replica"):
            self.phase(step, "Ok")
        clean.configure_plugin(self.handler)
        self.assertTrue(self.plugin.bkbase_v4_resources["ready"])

    def test_periodic_failed_resource_stops_and_keeps_evidence_without_retry(self):
        self.phase("clean", "Failed", "verified failure")
        result = clean.configure_plugin(self.handler)
        self.assertEqual(result["task_state"], TaskState.FAILED)
        self.assertEqual(self.writes, [])
        self.assertTrue(self.plugin.bkbase_v4_resources["blocked"])
        self.assertEqual(self.plugin.bkbase_v4_resources["message"], "verified failure")

    def test_clean_retry_success_ignores_old_failed_receipt_until_formal_get(self):
        self.phase("clean", "Failed", "old failure")
        self.clean_put.side_effect = lambda **payload: self.put_with_stale_failure("clean", payload)
        clean.reset_plugin_operation(self.plugin)

        result = clean.configure_plugin(self.handler)
        self.assertIsNone(result["task_state"])
        self.assertFalse(self.plugin.bkbase_v4_resources["blocked"])
        self.storage_put.assert_not_called()

        self.phase("clean", "Ok")
        clean.configure_plugin(self.handler)
        self.assertTrue(self.plugin.bkbase_v4_resources["ready"])
        self.clean_put.assert_called_once()

    def test_storage_retry_success_ignores_old_failed_receipt_until_formal_get(self):
        self.phase("replica", "Failed", "old failure")
        self.storage_put.side_effect = lambda **payload: self.put_with_stale_failure("replica", payload)
        clean.reset_plugin_operation(self.plugin)

        result = clean.configure_plugin(self.handler)
        self.assertIsNone(result["task_state"])
        self.assertFalse(self.plugin.bkbase_v4_resources["blocked"])
        clean.configure_plugin(self.handler)  # 正式 GET 尚为 Pending。
        self.assertFalse(self.plugin.bkbase_v4_resources["blocked"])

        self.phase("replica", "Failed", "new formal failure")
        result = clean.configure_plugin(self.handler)
        self.assertEqual(result["task_state"], TaskState.FAILED)
        self.assertTrue(self.plugin.bkbase_v4_resources["blocked"])
        self.assertEqual(self.plugin.bkbase_v4_resources["message"], "new formal failure")
        self.storage_put.assert_called_once()

    def put_with_stale_failure(self, step, payload):
        receipt = deepcopy(self.remote[step])
        self.put(step, payload)
        return receipt

    def test_pending_and_running_resources_are_not_written_on_explicit_retry(self):
        self.phase("main", "Pending")
        # Desired drift may exist, but pending must never be overwritten in a retry.
        self.remote["main"]["spec"]["taskFieldSetting"] = {"prior_setting": 1}
        clean.reset_plugin_operation(self.plugin)
        clean.configure_plugin(self.handler)
        self.assertEqual(self.writes, [])
        self.phase("main", "Failed", "later failure")
        clean.configure_plugin(self.handler)
        self.assertEqual(self.writes, [])
        self.assertEqual(self.plugin.bkbase_v4_resources["message"], "later failure")

    def test_timeout_does_not_resubmit_old_failed_revision_at_next_beat(self):
        self.phase("clean", "Failed", "old phase still visible")
        self.clean_put.side_effect = APIRequestError("bk_base_v4", "/clean", "unknown")
        clean.reset_plugin_operation(self.plugin)
        clean.configure_plugin(self.handler)
        clean.configure_plugin(self.handler)
        self.clean_put.assert_called_once()
        self.assertTrue(self.plugin.bkbase_v4_resources["blocked"])
        self.assertEqual(self.plugin.bkbase_v4_resources["message"], "old phase still visible")

    def test_failed_clean_may_retry_before_result_table_exists(self):
        self.plugin.bkbase_v4_resources.pop("result_table")
        self.verify_rt.side_effect = AssertionError("No formal output before Clean is running")
        self.phase("clean", "Failed", "initial publish failed")
        clean.reset_plugin_operation(self.plugin)
        clean.configure_plugin(self.handler)
        self.assertEqual(self.writes, ["clean"])
        self.verify_rt.assert_not_called()

    def test_storage_timeout_leaves_one_attempt_and_preserves_failure(self):
        self.phase("replica", "Failed", "formal replica failure")
        self.storage_put.side_effect = APIRequestError(module_name="bk_base_v4", url="/storage", result="unknown")
        clean.reset_plugin_operation(self.plugin)
        clean.configure_plugin(self.handler)
        clean.configure_plugin(self.handler)
        self.storage_put.assert_called_once()
        self.assertEqual(self.storage_put.call_args.kwargs["name"], "replica")
        self.clean_put.assert_not_called()
        self.assertTrue(self.plugin.bkbase_v4_resources["blocked"])
        self.assertEqual(self.plugin.bkbase_v4_resources["message"], "formal replica failure")

    def test_recovery_does_not_put_mismatched_storage_identity(self):
        self.phase("main", "Failed", "old failure")
        self.remote["main"]["metadata"]["namespace"] = "other"
        clean.reset_plugin_operation(self.plugin)
        self.assertIsNone(clean.configure_plugin(self.handler))
        self.storage_put.assert_not_called()
        self.assertIn("identity mismatch", self.plugin.bkbase_v4_resources["message"])

    def test_regular_targeted_configure_still_updates_a_healthy_changed_clean(self):
        self.plugin.bkbase_v4_resources["blocked"] = False
        self.remote["clean"]["spec"]["filter_rules"] = [{"prior": "rule"}]
        self.clean_put.side_effect = lambda **kwargs: {**self.remote["clean"], "status": {"phase": "Pending"}}
        clean.reset_plugin_operation(self.plugin)
        clean.configure_plugin(self.handler)
        self.clean_put.assert_called_once()
        self.assertEqual(self.clean_put.call_args.kwargs["spec"]["filter_rules"], [])
        self.storage_put.assert_not_called()

    def test_targeted_task_arms_retry_through_existing_reset_but_periodic_does_not(self):
        mocked = SimpleNamespace(create_or_update=mock.Mock())
        entry = tasks.create_or_update_plugin_etl.__wrapped__.__wrapped__
        with mock.patch.object(tasks.CollectorPlugin.objects, "filter", return_value=[self.plugin]), mock.patch.object(
            tasks, "PluginEtlHandler", return_value=mocked
        ), mock.patch.object(clean, "pending_plugins", return_value=[self.plugin]), mock.patch.object(
            clean, "reset_plugin_operation", wraps=clean.reset_plugin_operation
        ) as reset:
            entry()
            reset.assert_not_called()
            entry(1)
        reset.assert_called_once_with(self.plugin, retry_failed=None)

    def test_explicit_retry_can_check_remote_failure_when_local_ready_is_stale(self):
        self.plugin.bkbase_v4_resources.update(ready=True, blocked=False)
        self.phase("main", "Failed")
        clean.reset_plugin_operation(self.plugin, retry_failed=True)
        self.assertFalse(self.plugin.bkbase_v4_resources["ready"])
        clean.configure_plugin(self.handler)
        self.assertEqual(self.writes, ["main"])
        clean.reset_plugin_operation(self.plugin, retry_failed=True)
        self.phase("main", "Failed")
        clean.configure_plugin(self.handler)
        self.assertEqual(self.writes, ["main"])

    def test_reset_clears_plugin_deploy_retry_markers_before_ordinary_maintenance(self):
        marker = {"ref": self.clean_ref}
        self.plugin.bkbase_v4_resources["blocked"] = False
        self.plugin.bkbase_v4_resources.update(
            plugin_deploy_retry_clean=marker,
            plugin_deploy_retry_main={"ref": self.ref("DataStorage", "main")},
            plugin_retry_steps=["replica"],
        )

        clean.reset_plugin_operation(self.plugin)

        self.assertFalse(any(key.startswith("plugin_deploy_retry_") for key in self.plugin.bkbase_v4_resources))
        self.assertEqual(self.plugin.bkbase_v4_resources["plugin_retry_steps"], ["replica"])
        self.assertEqual(self.plugin.bkbase_v4_resources["clean"], self.clean_ref)

    def retry_deployment(self, *, raise_errors=False):
        steps = clean.plugin_deploy_retry_steps(self.plugin.bkbase_v4_resources)
        return clean.configure_plugin(self.handler, raise_errors=raise_errors, deploy_retry_steps=steps)

    def test_deploy_retry_resumes_bound_clean_and_keeps_unbound_storage_first_create(self):
        self.plugin.bkbase_v4_resources["storages"] = {"main": self.ref("DataStorage", "main")}
        self.remote["replica"] = None
        self.phase("clean", "Failed", "original Clean failure")
        self.storage_config.return_value = {"tableInfo": {"expire": 7}}
        create = self.enterContext(
            mock.patch.object(
                storage.api.bk_base_v4,
                "data_storage_create",
                return_value={
                    "kind": "DataStorage",
                    "metadata": {"tenant": "tenant_a", "namespace": "audit", "name": "replica", "annotations": {}},
                    "spec": {"tableInfo": {}},
                    "status": {"phase": "Pending"},
                },
            )
        )

        self.retry_deployment()
        self.assertEqual(self.writes, ["clean"])
        self.storage_put.assert_not_called()
        create.assert_not_called()

        self.phase("clean", "Ok")
        self.retry_deployment()

        self.clean_put.assert_called_once()
        create.assert_called_once()
        self.assertEqual(create.call_args.kwargs["metadata"]["name"], "replica")

    def test_deploy_retry_unknown_clean_put_is_not_reissued_by_strict_or_periodic_configure(self):
        self.phase("clean", "Failed", "old Clean failure")
        self.remote["clean"]["spec"].update(config_revision=10, deploy_revision=9)
        self.clean_put.side_effect = APIRequestError(module_name="bk_base_v4", url="/clean", result="unknown")

        self.retry_deployment()
        self.retry_deployment()
        clean.configure_plugin(self.handler)  # must_publish still applies to the stale remote revision.

        self.clean_put.assert_called_once()
        self.storage_put.assert_not_called()

    def test_deploy_retry_unknown_storage_put_is_not_reissued_by_strict_or_periodic_configure(self):
        self.plugin.bkbase_v4_resources["storages"] = {"main": self.ref("DataStorage", "main")}
        self.phase("main", "Failed", "old DataStorage failure")
        self.storage_config.return_value = {"tableInfo": {"desired_setting": "changed"}}
        self.storage_put.side_effect = APIRequestError(module_name="bk_base_v4", url="/storage", result="unknown")

        self.retry_deployment()
        self.retry_deployment()
        clean.configure_plugin(self.handler)  # ordinary changed-spec update must observe, not repeat the PUT.

        self.assertEqual(
            sum(call.kwargs["name"] == "main" for call in self.storage_put.call_args_list),
            1,
        )
        self.clean_put.assert_not_called()

    def test_deploy_retry_pre_send_failure_releases_claim_for_safe_retry(self):
        self.phase("clean", "Failed", "old Clean failure")
        self.plugin.bkbase_v4_resources["poll_count"] = 100
        self.clean_put.side_effect = InitDeadlineBeforeSend("deadline before request dispatch")

        with self.assertRaises(InitDeadlineBeforeSend):
            self.retry_deployment(raise_errors=True)

        self.assertNotIn("plugin_deploy_retry_clean", self.plugin.bkbase_v4_resources)
        self.clean_put.side_effect = lambda **payload: self.put("clean", payload)
        self.retry_deployment(raise_errors=True)

        self.assertEqual(self.clean_put.call_count, 2)
        self.assertEqual(self.writes, ["clean"])

    def test_one_deploy_resumes_both_original_steps_despite_blocked_flag_changing(self):
        main_ref = self.ref("DataStorage", "main")
        self.plugin.bkbase_v4_resources["storages"] = {"main": main_ref}
        steps = {"clean": self.clean_ref, "main": main_ref}
        self.phase("clean", "Failed")
        self.phase("main", "Failed")

        clean.configure_plugin(self.handler, deploy_retry_steps=steps)
        self.assertFalse(self.plugin.bkbase_v4_resources["blocked"])
        self.phase("clean", "Ok")
        clean.configure_plugin(self.handler, deploy_retry_steps=steps)

        self.assertEqual(self.writes, ["clean", "main"])

    def test_one_deploy_never_retries_same_step_after_observed_progress(self):
        self.plugin.bkbase_v4_resources["poll_count"] = 60
        steps = {"clean": self.clean_ref}
        self.phase("clean", "Failed")

        clean.configure_plugin(self.handler, deploy_retry_steps=steps)
        clean.configure_plugin(self.handler, deploy_retry_steps=steps)  # GET sees Pending.
        self.phase("clean", "Failed")
        observed = clean.configure_plugin(self.handler, deploy_retry_steps=steps)

        self.assertEqual(self.writes, ["clean"])
        self.assertEqual(observed["task_state"], TaskState.FAILED)

    def test_unknown_unbound_storage_post_retries_on_native_missing_and_blocks_on_gateway_404(self):
        self.remote["main"] = None
        self.handler.build_storage_config = lambda: (
            {"storage_type": "es", "storage_cluster": "es_a", "expires": 7},
            None,
        )
        gateway_404 = APIRequestError(module_name="bk_base_v4", url="/storage", result="gateway 404")
        gateway_404.http_status = 404
        with mock.patch.object(storage, "CollectorPlugin", SimpleNamespace), mock.patch.object(
            storage.api.bk_base_v4,
            "data_storage_create",
            side_effect=APIRequestError(module_name="bk_base_v4", url="/storage", result="unknown"),
        ) as create:
            self.plugin.refresh_from_db = mock.Mock()
            self.retry_deployment()
            # 网关 HTTP 404 不视为原生不存在，保持只观察不重发
            with mock.patch.object(storage, "get_native_resource_or_none", side_effect=gateway_404):
                clean.configure_plugin(self.handler)
            create.assert_called_once()
            # 平台明确原生不存在（HTTP 200 resource_not_found）时允许按原 Ref 重发
            clean.configure_plugin(self.handler)
            self.assertEqual(create.call_count, 2)
        pending = self.plugin.bkbase_v4_resources
        self.assertNotIn("main", pending.get("storages", {}))

    def test_first_clean_not_dispatched_can_create_on_next_run(self):
        self.plugin.bkbase_v4_resources.pop("clean")
        self.params.update(bk_biz_id=7, result_table_name="input")
        self.plugin.refresh_from_db = mock.Mock()
        self.remote["clean"] = None
        with mock.patch.object(clean, "CollectorPlugin", SimpleNamespace), mock.patch.object(
            clean.api.bk_base_v4, "clean_create", side_effect=InitDeadlineBeforeSend("not sent")
        ) as create:
            with self.assertRaises(InitDeadlineBeforeSend):
                clean.configure_plugin(self.handler, raise_errors=True)
            create.side_effect = lambda **request: {
                "kind": "Clean",
                "metadata": request["metadata"],
                "status": {"phase": "Pending"},
            }
            clean.configure_plugin(self.handler, raise_errors=True)

        self.assertEqual(create.call_count, 2)
        self.assertEqual(create.call_args_list[0].kwargs["metadata"], create.call_args_list[1].kwargs["metadata"])

    def test_deploy_retry_does_not_write_pending_or_running_bound_storage(self):
        self.plugin.bkbase_v4_resources["storages"] = {"main": self.ref("DataStorage", "main")}
        self.storage_config.return_value = {"tableInfo": {"desired_setting": "changed"}}

        steps = clean.plugin_deploy_retry_steps(self.plugin.bkbase_v4_resources)
        for phase in ("Pending", "Running"):
            with self.subTest(phase=phase):
                self.phase("main", phase)
                clean.configure_plugin(self.handler, deploy_retry_steps=steps)

        self.assertFalse(any(call.kwargs["name"] == "main" for call in self.storage_put.call_args_list))

    def test_deploy_retry_keeps_imported_resources_in_observe_only_mode(self):
        from services.web.bkbase.resource_migration import (
            MIGRATION_BINDING_KEY,
            MIGRATION_MAINTENANCE_KEY,
        )

        self.plugin.bkbase_v4_resources[MIGRATION_BINDING_KEY] = {"source": "import"}
        observe = self.enterContext(
            mock.patch(
                "services.web.bkbase.resource_migration.observe_imported_resource",
                return_value={"task_state": TaskState.STOPPED},
            )
        )

        self.retry_deployment()

        observe.assert_called_once()
        self.assertNotIn(MIGRATION_MAINTENANCE_KEY, self.plugin.bkbase_v4_resources)

    def test_periodic_configure_reads_deploy_retry_marker_after_waiting_for_lock(self):
        ref = self.ref("DataStorage", "main")
        self.plugin.bkbase_v4_resources["storages"] = {"main": ref}
        self.phase("main", "Failed", "old DataStorage failure")
        self.storage_config.side_effect = lambda params: (
            {"tableInfo": {"desired_setting": "changed"}} if params["storage_cluster"] == "es_a" else {"tableInfo": {}}
        )

        @contextmanager
        def marker_before_lock(context, resource_ref):
            with self.lock(context, resource_ref):
                if resource_ref == ref:
                    self.plugin.bkbase_v4_resources["plugin_deploy_retry_main"] = {"ref": deepcopy(ref)}
                yield

        with mock.patch.object(storage, "resource_lock", side_effect=marker_before_lock):
            clean.configure_plugin(self.handler)

        self.assertFalse(any(call.kwargs["name"] == "main" for call in self.storage_put.call_args_list))

    def test_deploy_retry_never_recreates_missing_or_updates_foreign_resource(self):
        ref = self.ref("DataStorage", "main")
        self.plugin.bkbase_v4_resources["storages"] = {"main": ref}
        create = self.enterContext(mock.patch.object(storage.api.bk_base_v4, "data_storage_create"))

        self.remote["main"] = None
        self.retry_deployment()
        create.assert_not_called()
        self.storage_put.assert_not_called()

        self.plugin.bkbase_v4_resources["blocked"] = True
        self.remote["main"] = self.resource(
            ref, {"tableInfo": {"source": self.rt, "storage": self.ref("ElasticSearch", "es")}}
        )
        self.remote["main"]["metadata"]["namespace"] = "foreign"
        self.phase("main", "Failed", "foreign resource")
        self.retry_deployment()

        create.assert_not_called()
        self.storage_put.assert_not_called()

        for key, foreign in (
            ("source", self.ref("ResultTable", "foreign_rt")),
            ("storage", self.ref("ElasticSearch", "foreign_cluster")),
        ):
            with self.subTest(binding=key):
                self.plugin.bkbase_v4_resources["blocked"] = True
                self.remote["main"] = self.resource(
                    ref, {"tableInfo": {"source": self.rt, "storage": self.ref("ElasticSearch", "es")}}
                )
                self.remote["main"]["spec"]["tableInfo"][key] = foreign
                self.phase("main", "Failed", f"foreign {key}")
                self.storage_put.reset_mock()
                self.retry_deployment()
                create.assert_not_called()
                self.storage_put.assert_not_called()

    def test_new_downstream_create_with_unknown_outcome_is_not_repeated_by_beat(self):
        self.remote["main"] = None
        self.enterContext(mock.patch.object(storage, "normalize_physical_table_name"))
        self.handler.build_storage_config = lambda: (
            {"storage_type": "es", "storage_cluster": "es_a", "expires": 7},
            None,
        )
        create = self.enterContext(
            mock.patch.object(
                storage.api.bk_base_v4,
                "data_storage_create",
                side_effect=APIRequestError(module_name="bk_base_v4", url="/storage", result="unknown"),
            )
        )
        clean.reset_plugin_operation(self.plugin)
        clean.configure_plugin(self.handler)
        clean.configure_plugin(self.handler)
        create.assert_called_once()
        self.assertIn("unconfirmed", self.plugin.bkbase_v4_resources["message"])

    def save_from_product(self, field_path):
        """经更新资源、持久化和按 ID 的真实任务入口重放保存。"""
        plugin = self.plugin
        plugin.collector_plugin_name = "Synthetic plugin"
        plugin.collector_plugin_name_en = "synthetic_plugin"
        plugin.etl_config = "bk_log_json"
        plugin.etl_params = {"retain_original_text": True, "path": "original"}
        plugin.extra_fields = []
        storage_fields = {
            "retention": 7,
            "allocation_min_days": 0,
            "storage_replies": 1,
            "storage_shards_nums": 1,
            "storage_shards_size": 10,
        }
        vars(plugin).update(storage_fields)

        def save_config(**config):
            vars(plugin).update(deepcopy(config))
            return 1

        build_spec = clean.build_clean_spec.return_value
        clean.build_clean_spec.side_effect = lambda *args, **kwargs: {
            **build_spec,
            "filter_rules": [] if plugin.etl_params["path"] == "original" else [{"type": "new"}],
        }
        handler = SimpleNamespace(create_or_update=lambda: clean.configure_plugin(self.handler))
        entry = tasks.create_or_update_plugin_etl.__wrapped__.__wrapped__
        endpoint = plugin_resources.UpdatePluginResource()
        request = endpoint.RequestSerializer(
            data={
                "collector_plugin_id": 1,
                "namespace": "audit",
                "etl_config": "bk_log_json",
                "etl_params": {"path": field_path},
            }
        )
        request.is_valid(raise_exception=True)
        with mock.patch.object(tasks.CollectorPlugin.objects, "get", return_value=plugin), mock.patch.object(
            tasks.CollectorPlugin.objects, "filter"
        ) as plugins, mock.patch.object(tasks, "PluginEtlHandler", return_value=handler), mock.patch.object(
            endpoint, "build_in_config", return_value=storage_fields
        ), mock.patch.object(
            plugin_resources.GlobalMetaConfig, "get", return_value=1
        ), mock.patch.object(
            plugin_resources.api.bk_log, "update_collector_plugin", return_value={"collector_plugin_id": 1}
        ), mock.patch.object(
            plugin_resources.create_or_update_plugin_etl, "delay", side_effect=entry
        ) as enqueue:
            plugins.return_value.update.side_effect = save_config
            plugins.return_value.__iter__.side_effect = lambda: iter((plugin,))
            self.assertEqual(endpoint.perform_request(request.validated_data), {"collector_plugin_id": 1})
        return enqueue

    def test_product_changed_save_updates_healthy_clean_even_when_storage_failed(self):
        self.phase("main", "Failed", "storage configuration failed")
        self.plugin.bkbase_v4_resources["plugin_retry_steps"] = []
        self.clean_put.side_effect = lambda **kwargs: {
            **self.remote["clean"],
            "spec": kwargs["spec"],
            "status": {"phase": "Pending"},
        }
        self.save_from_product("updated")
        self.clean_put.assert_called_once()
        self.assertEqual(self.clean_put.call_args.kwargs["spec"]["filter_rules"], [{"type": "new"}])
        self.storage_put.assert_not_called()
        self.assertNotIn("plugin_retry_steps", self.plugin.bkbase_v4_resources)

    def test_product_same_config_save_retries_failed_storage_once_even_if_outcome_is_unknown(self):
        self.phase("replica", "Failed", "formal failure")
        self.storage_put.side_effect = APIRequestError(module_name="bk_base_v4", url="/storage", result="unknown")
        self.save_from_product("original")
        clean.configure_plugin(self.handler)
        self.clean_put.assert_not_called()
        self.storage_put.assert_called_once()
        self.assertEqual(self.storage_put.call_args.kwargs["name"], "replica")
        self.assertTrue(self.plugin.bkbase_v4_resources["blocked"])
