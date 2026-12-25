"""严格两段初始化的依赖边界和续跑行为。"""
import os
from io import StringIO
from types import SimpleNamespace
from unittest import mock

from bk_resource import resource
from django.conf import settings
from django.core.management.base import CommandError
from django.db.backends.dummy.base import DatabaseWrapper
from django.test import SimpleTestCase, TestCase, override_settings

from apps.meta.models import Field, GlobalMetaConfig
from apps.meta.utils.builtin_assets import get_builtin_asset_system_id
from apps.permission.handlers.resource_types import ResourceEnum
from services.web.bkbase import snapshot_clean_provision
from services.web.bkbase import source as bkbase_source
from services.web.bkbase.exceptions import (
    BKBasePluginSourceNotFound,
    BKBasePluginSourceNotReady,
    BKBaseResourceMappingError,
)
from services.web.databus.collector_plugin.handlers import (
    EventCollectorEtlHandler,
    PluginEtlHandler,
)
from services.web.databus.constants import (
    COLLECTOR_PLUGIN_ID,
    DORIS_EVENT_PHYSICAL_TABLE_NAME_KEY,
    JoinDataType,
    PluginSceneChoices,
)
from services.web.databus.models import CollectorPlugin, Snapshot
from services.web.entry.constants import (
    AUDIT_DOC_CONFIG_KEY,
    INIT_SYSTEM_RULE_AUDIT_FINISHED_KEY,
    INIT_SYSTEM_RULE_AUDIT_STRATEGY_ID_KEY,
)
from services.web.entry.init.base import SystemInitHandler
from services.web.entry.init.deploy import StrictSystemInit
from services.web.entry.init.deploy_diagnostics import (
    deploy_command,
    log_deploy_result,
    set_deploy_step,
)
from services.web.entry.init.v4_wait import V4InitWait
from services.web.scene.constants import (
    DEFAULT_SCENE_NAME,
    BindingType,
    ResourceVisibilityType,
)
from services.web.scene.models import ResourceBinding, ResourceBindingScene, Scene
from services.web.strategy_v2.constants import (
    StrategySource,
    StrategyStatusChoices,
    StrategyType,
)
from services.web.strategy_v2.models import Strategy
from tests.test_entry.test_deploy_storage import deployment_env


class DeployDiagnosticCallbackTests(SimpleTestCase):
    def test_process_logger_failure_preserves_command_and_worker_progress(self):
        stdout = StringIO()
        snapshot = Snapshot(
            id=1,
            system_id=get_builtin_asset_system_id(),
            resource_type_id=ResourceEnum.RISK.id,
            join_data_type=JoinDataType.ASSET,
        )
        with (
            deploy_command(stdout, "deploy_init", "测试") as progress,
            mock.patch(
                "services.web.entry.init.deploy_diagnostics.logger.info",
                side_effect=RuntimeError("synthetic broken log handler"),
            ),
        ):
            set_deploy_step("Redis")
            log_deploy_result("InitRedis", "default", "已登记")
            snapshot_clean_provision._log_snapshot(snapshot, {"operation_id": "existing"}, "等待 DataId")
            progress.finish("测试完成")
        self.assertIn("步骤：Redis", stdout.getvalue())
        self.assertIn("测试完成", stdout.getvalue())

    def test_metadata_log_failure_does_not_break_remaining_commit_callbacks(self):
        connection = DatabaseWrapper({})
        connection.in_atomic_block = True
        handler = SystemInitHandler()
        completed = []
        with (
            deploy_command(StringIO(), "deploy_init", "测试"),
            mock.patch("django.db.transaction.get_connection", return_value=connection),
            mock.patch.multiple(
                handler,
                init_doc_config=mock.DEFAULT,
                init_sdk_config=mock.DEFAULT,
                init_agent_config=mock.DEFAULT,
                init_rum_config=mock.DEFAULT,
            ),
            mock.patch(
                "services.web.entry.init.base.log_deploy_result", side_effect=RuntimeError("synthetic logger failure")
            ),
        ):
            handler.init_global_meta_config()
            connection.on_commit(lambda: completed.append(True))
            connection.in_atomic_block = False
            with self.assertLogs("django.db.backends.base", level="ERROR") as emitted:
                connection.run_and_clear_commit_hooks()
        self.assertIn("synthetic logger failure", emitted.output[0])
        self.assertEqual(completed, [True])


@override_settings(
    BKBASE_API_VERSION="v4",
    BKBASE_V4_TENANT="tenant_a",
    BKBASE_V4_NAMESPACE="audit",
    BKBASE_V4_STREAM_CLUSTER="StreamCluster/audit/primary",
    BKBASE_V4_BATCH_CLUSTER="BatchCluster/audit/primary",
    ASSET_RT_STORAGE_CLUSTER="hdfs",
    BKAPP_ENABLE_ITSM_V4=False,
)
class StrictDeployInitTests(TestCase):
    def setUp(self):
        self.enterContext(mock.patch.dict(os.environ, deployment_env()))
        self.enterContext(
            mock.patch("requests.sessions.Session.request", side_effect=AssertionError("Unexpected HTTP"))
        )
        from services.web.entry.init.deploy import StrictSystemInit
        from services.web.entry.init.deploy_storage import validate_deployment

        self.handler = SystemInitHandler()
        self.init = StrictSystemInit(self.handler, validate_deployment())

    def plugin(self, plugin_id, scene):
        return CollectorPlugin.objects.create(
            namespace=settings.DEFAULT_NAMESPACE,
            collector_plugin_id=plugin_id,
            plugin_scene=scene,
            collector_plugin_name=f"test-{plugin_id}",
            collector_plugin_name_en=f"test_{plugin_id}",
            bkdata_biz_id=1,
            table_id=0,
            index_set_id=0,
        )

    def test_bootstrap_does_not_call_current_release_api_or_wait_for_puller(self):
        forbidden = ("init_snapshot", "init_asset", "init_event", "init_system_rule_audit", "init_es", "init_doris")
        calls = [
            self.enterContext(mock.patch.object(self.handler, method, side_effect=AssertionError(method)))
            for method in forbidden
        ]
        with mock.patch.object(self.handler, "init_redis"), mock.patch.object(
            self.handler, "init_standard_fields"
        ), mock.patch.object(self.handler, "init_global_meta_config"):
            self.init.bootstrap()
        self.assertEqual(GlobalMetaConfig.get("event_es_cluster_id"), 11)
        self.assertFalse(any(call.called for call in calls))

    @override_settings(BKAPP_AUDIT_ACCESS_GUIDE="https://synthetic.example/private", BKAPP_AGENT_AUTH_CONFIG="{}")
    def test_local_field_and_metadata_diagnostics_do_not_expose_configuration(self):
        with (
            self.assertLogs("app", level="INFO") as emitted,
            deploy_command(StringIO(), "deploy_init", "测试"),
            self.captureOnCommitCallbacks(execute=True),
        ):
            self.handler.init_standard_fields()
            self.handler.init_global_meta_config()
        output = "\n".join(emitted.output)
        self.assertIn("审计本地标准字段", output)
        self.assertIn("审计本地基础元数据", output)
        self.assertNotIn("synthetic.example", output)
        self.assertNotIn("已确认就绪", output)
        self.assertTrue(Field.objects.filter(is_built_in=True).exists())
        self.assertEqual(
            GlobalMetaConfig.get(AUDIT_DOC_CONFIG_KEY)["audit_access_guide"], "https://synthetic.example/private"
        )

    def test_finalize_initializes_both_bklog_plugins_and_reuses_saved_ids(self):
        regular = self.plugin(101, PluginSceneChoices.COLLECTOR)
        GlobalMetaConfig.set(
            COLLECTOR_PLUGIN_ID,
            regular.collector_plugin_id,
            config_level="namespace",
            instance_key=settings.DEFAULT_NAMESPACE,
        )
        self.plugin(102, PluginSceneChoices.EVENT)
        with mock.patch(
            "services.web.entry.init.deploy.resource.databus.collector_plugin.create_plugin"
        ) as create, mock.patch.object(self.handler, "init_event") as create_event:
            self.assertEqual([p.collector_plugin_id for p in self.init.ensure_plugins()], [101, 102])
        create.assert_not_called()
        create_event.assert_not_called()
        regular.delete()
        with self.assertRaises(BKBaseResourceMappingError):
            self.init.ensure_plugins()

    def _bind_configured_default_plugin_data_ids(self, plugins):
        self.init.allow_default_plugin_data_id_binding = True
        binder = getattr(self.init, "bind_configured_default_plugin_data_ids", None)
        self.assertTrue(callable(binder), "deploy-init needs its opt-in default plugin DataID binding step")
        return binder(plugins)

    def test_finalize_suggests_data_id_then_reuses_registered_plugins_on_rerun(self):
        collector_variable = "BKAPP_INIT_BKBASE_V4_COLLECTOR_DATA_ID"
        event_variable = "BKAPP_INIT_BKBASE_V4_EVENT_DATA_ID"
        self.init.allow_default_plugin_data_id_binding = True
        self.init.wait = SimpleNamespace(until_ready=lambda _operation, advance: advance())

        registered = []

        def register_collector(namespace, is_default):
            self.assertEqual(namespace, settings.DEFAULT_NAMESPACE)
            self.assertTrue(is_default)
            plugin = self.plugin(801, PluginSceneChoices.COLLECTOR)
            GlobalMetaConfig.set(
                COLLECTOR_PLUGIN_ID,
                plugin.collector_plugin_id,
                config_level="namespace",
                instance_key=settings.DEFAULT_NAMESPACE,
            )
            registered.append(plugin)

        register_event = mock.Mock(side_effect=lambda: registered.append(self.plugin(802, PluginSceneChoices.EVENT)))
        event_handler = SimpleNamespace(update_or_create_rt=register_event)

        with mock.patch.dict(os.environ, {collector_variable: "", event_variable: ""}), mock.patch.object(
            self.init, "apply_deployment"
        ), mock.patch.object(self.handler, "init_snapshot"), mock.patch.object(
            self.handler, "init_system"
        ), mock.patch.object(
            self.handler, "init_asset"
        ), mock.patch.object(
            StrictSystemInit, "assets_pending", return_value={}
        ), mock.patch.object(
            StrictSystemInit, "rule_pending", return_value={}
        ), mock.patch.object(
            PluginEtlHandler,
            "create_or_update",
            side_effect=BKBasePluginSourceNotFound(message="Expected one plugin DataSource; matched 0"),
        ), mock.patch(
            "services.web.entry.init.deploy.resource.databus.collector_plugin.create_plugin",
            side_effect=register_collector,
        ) as create_plugin, mock.patch(
            "services.web.entry.init.deploy.EventHandler", return_value=event_handler
        ) as create_event:
            output = StringIO()
            with self.assertRaises(CommandError):
                with deploy_command(output, "deploy_init", "测试"):
                    self.init.finalize()
        self.assertIn(collector_variable, output.getvalue())
        self.assertEqual([plugin.collector_plugin_id for plugin in registered], [801, 802])
        regular, event = registered
        create_plugin.assert_called_once_with(namespace=settings.DEFAULT_NAMESPACE, is_default=True)
        create_event.assert_called_once_with()
        register_event.assert_called_once_with()
        regular.refresh_from_db()
        event.refresh_from_db()
        self.assertEqual([regular.collector_plugin_id, event.collector_plugin_id], [801, 802])
        self.assertEqual(regular.bkbase_v4_resources, {})
        self.assertEqual(event.bkbase_v4_resources, {})

        collector_attempts = 0

        def bind(plugin, raw_data_id):
            nonlocal collector_attempts
            if plugin.pk == regular.pk:
                collector_attempts += 1
                if collector_attempts == 1:
                    raise BKBasePluginSourceNotReady(message="Plugin DataId is not ready")
            binding = {
                "data_source": {
                    "kind": "DataSource",
                    "tenant": "tenant_a",
                    "namespace": "audit",
                    "name": f"source_{raw_data_id}",
                },
                "data_id": {
                    "kind": "DataId",
                    "tenant": "tenant_a",
                    "namespace": "audit",
                    "name": f"data_{raw_data_id}",
                },
                "source_raw_data_id": raw_data_id,
                "source_bk_biz_id": 1,
                "ready": True,
            }
            plugin.bkbase_v4_resources = binding
            plugin.save(update_fields=["bkbase_v4_resources"])
            return binding

        def require_binding(handler, **kwargs):
            self.assertEqual(handler.plugin.bkbase_v4_resources.get("source_raw_data_id"), 8011)

        self.init.wait = V4InitWait(30)
        with mock.patch.dict(os.environ, {collector_variable: "8011", event_variable: "8022"},), mock.patch.object(
            self.init, "apply_deployment"
        ), mock.patch.object(self.handler, "init_snapshot"), mock.patch.object(
            self.handler, "init_system"
        ), mock.patch.object(
            self.handler, "init_asset"
        ), mock.patch.object(
            StrictSystemInit, "assets_pending", return_value={}
        ), mock.patch.object(
            StrictSystemInit, "rule_pending", return_value={}
        ), mock.patch.object(
            PluginEtlHandler, "create_or_update", autospec=True, side_effect=require_binding
        ), mock.patch.object(
            EventCollectorEtlHandler, "create_or_update", return_value=None
        ), mock.patch.object(
            bkbase_source,
            "bind_default_plugin_by_data_id",
            side_effect=bind,
        ) as bind_source, mock.patch(
            "services.web.entry.init.deploy.resource.databus.collector_plugin.create_plugin"
        ) as create_plugin, mock.patch(
            "services.web.entry.init.deploy.EventHandler",
            side_effect=AssertionError("Event plugin was already registered"),
        ) as create_event, mock.patch(
            "services.web.entry.init.v4_wait.sleep"
        ), mock.patch(
            "services.web.entry.init.deploy.set_deploy_step", wraps=set_deploy_step
        ) as mocked_step:
            output = StringIO()
            with deploy_command(output, "deploy_init", "测试"):
                self.init.finalize()

        self.assertCountEqual(
            [(call.args[0].collector_plugin_id, call.args[1]) for call in bind_source.call_args_list],
            [(801, 8011), (801, 8011), (802, 8022)],
        )
        # 轮询等待期间“默认插件 DataID 回读”步骤只播报一次，避免刷重复日志
        self.assertEqual(
            [call.args[0] for call in mocked_step.call_args_list].count("finalize / 默认插件 DataID 回读"),
            1,
        )
        regular.refresh_from_db()
        event.refresh_from_db()
        self.assertEqual(regular.bkbase_v4_resources["source_raw_data_id"], 8011)
        self.assertEqual(event.bkbase_v4_resources["source_raw_data_id"], 8022)
        create_plugin.assert_not_called()
        create_event.assert_not_called()

    def test_default_plugin_data_id_configuration_validation_and_reuse(self):
        regular = self.plugin(811, PluginSceneChoices.COLLECTOR)
        event = self.plugin(812, PluginSceneChoices.EVENT)
        collector_variable = "BKAPP_INIT_BKBASE_V4_COLLECTOR_DATA_ID"
        event_variable = "BKAPP_INIT_BKBASE_V4_EVENT_DATA_ID"
        with mock.patch.object(
            bkbase_source,
            "bind_default_plugin_by_data_id",
        ) as bind_source:
            for collector_id, event_id in (("0", ""), ("١٥", ""), ("8011", "8011")):
                with self.subTest(collector_id=collector_id, event_id=event_id), mock.patch.dict(
                    os.environ,
                    {collector_variable: collector_id, event_variable: event_id},
                ):
                    with self.assertRaises(BKBaseResourceMappingError):
                        self._bind_configured_default_plugin_data_ids([regular, event])
            bind_source.assert_not_called()

            regular_binding = {
                "data_id": {"kind": "DataId", "tenant": "tenant_a", "namespace": "audit", "name": "old_data"},
                "source_raw_data_id": 8011,
            }
            event_binding = {
                "data_id": {"kind": "DataId", "tenant": "tenant_a", "namespace": "audit", "name": "event_data"},
                "source_raw_data_id": 8022,
            }
            regular.bkbase_v4_resources = regular_binding
            event.bkbase_v4_resources = event_binding
            regular.save(update_fields=["bkbase_v4_resources"])
            event.save(update_fields=["bkbase_v4_resources"])
            with mock.patch.dict(os.environ, {collector_variable: "8011", event_variable: ""}):
                self._bind_configured_default_plugin_data_ids([regular, event])
            bind_source.assert_not_called()
            regular.refresh_from_db()
            event.refresh_from_db()
            self.assertEqual(regular.bkbase_v4_resources, regular_binding)
            self.assertEqual(event.bkbase_v4_resources, event_binding)

            event_binding["source_raw_data_id"] = 8011
            event.bkbase_v4_resources = event_binding
            event.save(update_fields=["bkbase_v4_resources"])
            with mock.patch.dict(os.environ, {collector_variable: "8011", event_variable: ""}):
                with self.assertRaises(BKBaseResourceMappingError):
                    self._bind_configured_default_plugin_data_ids([regular, event])
            bind_source.assert_not_called()

            with mock.patch.dict(os.environ, {collector_variable: "8022", event_variable: ""}):
                with self.assertRaises(BKBaseResourceMappingError):
                    self._bind_configured_default_plugin_data_ids([regular, event])
            bind_source.assert_not_called()

    def test_v3_and_init_system_strict_do_not_consume_default_plugin_data_ids(self):
        plugins = [self.plugin(821, PluginSceneChoices.COLLECTOR), self.plugin(822, PluginSceneChoices.EVENT)]
        with mock.patch.dict(
            os.environ,
            {
                "BKAPP_INIT_BKBASE_V4_COLLECTOR_DATA_ID": "not-a-number",
                "BKAPP_INIT_BKBASE_V4_EVENT_DATA_ID": "not-a-number",
            },
        ), override_settings(BKBASE_API_VERSION="v3"), mock.patch.object(
            bkbase_source,
            "bind_default_plugin_by_data_id",
        ) as bind_source:
            self._bind_configured_default_plugin_data_ids(plugins)
            bind_source.assert_not_called()

        deployment = object()
        runner = mock.Mock()
        with mock.patch("services.web.entry.init.base.StrictSystemInit", return_value=runner) as make_runner:
            SystemInitHandler().init_strict("finalize", deployment)
        make_runner.assert_called_once_with(mock.ANY, deployment)
        runner.finalize.assert_called_once_with()

    def test_formal_deploy_initializer_enables_data_id_recovery_and_strict_init_does_not(self):
        deployment = SimpleNamespace(apply=mock.Mock(), redis=[])
        handler = SystemInitHandler()
        runner = mock.Mock()
        with mock.patch("services.web.entry.init.base.StrictSystemInit", return_value=runner) as make_runner:
            handler.init_deployment(deployment)
        make_runner.assert_called_once_with(
            handler,
            deployment,
            wait=mock.ANY,
            allow_default_plugin_data_id_binding=True,
        )
        runner.bootstrap.assert_called_once_with()
        runner.finalize.assert_called_once_with()

    def test_plugins_pending_authorizes_retry_only_for_blocked_registered_plugin(self):
        registered = self.plugin(701, PluginSceneChoices.COLLECTOR)
        registered.bkbase_v4_resources = {
            "blocked": True,
            "clean": {"kind": "Clean", "tenant": "tenant_a", "namespace": "audit", "name": "clean_701"},
            "storages": {
                "main": {
                    "kind": "DataStorage",
                    "tenant": "tenant_a",
                    "namespace": "audit",
                    "name": "storage_701",
                }
            },
        }
        registered.save(update_fields=["bkbase_v4_resources"])
        new_plugin = self.plugin(702, PluginSceneChoices.COLLECTOR)

        with mock.patch(
            "services.web.entry.init.deploy.PluginEtlHandler.create_or_update",
            autospec=True,
            return_value={"task_state": "running"},
        ) as create_or_update:
            self.init.plugins_pending([registered, new_plugin])

        self.assertEqual(
            [call.kwargs["deploy_retry_steps"] for call in create_or_update.call_args_list],
            [
                {
                    "clean": registered.bkbase_v4_resources["clean"],
                    "main": registered.bkbase_v4_resources["storages"]["main"],
                },
                None,
            ],
        )

    def test_finalize_retries_unknown_bklog_create_only_without_saved_id(self):
        with mock.patch(
            "services.web.entry.init.deploy.resource.databus.collector_plugin.create_plugin",
            side_effect=TimeoutError("lost response"),
        ):
            with self.assertRaises(TimeoutError):
                self.init.ensure_plugins()
        self.assertFalse(CollectorPlugin.objects.exists())

        def create(**kwargs):
            self.plugin(201, PluginSceneChoices.COLLECTOR)
            GlobalMetaConfig.set(
                COLLECTOR_PLUGIN_ID, 201, config_level="namespace", instance_key=settings.DEFAULT_NAMESPACE
            )

        def event():
            self.plugin(202, PluginSceneChoices.EVENT)

        with mock.patch(
            "services.web.entry.init.deploy.resource.databus.collector_plugin.create_plugin", side_effect=create
        ), mock.patch("services.web.entry.init.deploy.EventHandler.update_or_create_rt", side_effect=event), mock.patch(
            "services.web.entry.init.deploy.EventHandler.__init__", return_value=None
        ):
            self.assertEqual([p.collector_plugin_id for p in self.init.ensure_plugins()], [201, 202])

    def test_finalize_waits_for_event_storage_and_manual_snapshot_before_default_flow(self):
        plugin = self.plugin(301, PluginSceneChoices.EVENT)
        plugin.bkbase_v4_resources = {"ready": True}
        plugin.has_storage = True
        plugin.save()
        Snapshot.objects.create(
            system_id=get_builtin_asset_system_id(),
            resource_type_id=ResourceEnum.MANUAL_EVENT.id,
            status="running",
            bkbase_table_id="manual_rt",
            join_data_type="asset",
        )
        with mock.patch.object(self.handler, "init_system_rule_audit", side_effect=AssertionError("too early")):
            pending = self.init.rule_pending()["event physical table"]
        self.assertIn("Doris", pending)
        self.assertIn("本次检查未发起 Flow", pending)

    def test_finalize_required_failure_is_not_success(self):
        Snapshot.objects.create(
            system_id=get_builtin_asset_system_id(),
            resource_type_id=ResourceEnum.RISK.id,
            status="failed",
            join_data_type="asset",
            status_msg="synthetic rejected",
        )
        with self.assertRaises(BKBaseResourceMappingError):
            self.init.assets_pending()

    def test_asset_rejection_summary_does_not_echo_persisted_free_text(self):
        snapshot = Snapshot.objects.create(
            system_id=get_builtin_asset_system_id(),
            resource_type_id=ResourceEnum.RISK.id,
            status="failed",
            join_data_type="asset",
            status_msg="synthetic legacy secret",
            bkbase_v4_resources={
                "source_provision": {
                    "operation_id": "safe-op-id",
                    "stage": "clean_failed",
                    "clean_step": {
                        "accepted": False,
                        "ref": {"name": "clean_risk", "namespace": "audit"},
                        "rejection": {"code": "1500102", "detail": "synthetic legacy secret"},
                    },
                }
            },
        )
        stdout = StringIO()
        with self.assertRaises(CommandError), deploy_command(stdout, "deploy_init", "测试"):
            self.init.assets_pending()
        detail = stdout.getvalue()
        self.assertIn(f"snapshot_id={snapshot.pk}", detail)
        self.assertIn("operation_id=safe-op-id", detail)
        self.assertIn("clean_risk", detail)
        self.assertIn("BKBase 明确拒绝 Clean 创建", detail)
        self.assertIn("1500102", detail)
        self.assertIn("参数错误", detail)
        self.assertNotIn("synthetic legacy secret", detail)

    def test_plugin_pending_names_observed_substep_without_using_platform_message(self):
        plugin = self.plugin(313, PluginSceneChoices.COLLECTOR)
        ref = {"kind": "DataStorage", "tenant": "tenant_a", "namespace": "audit", "name": "replica_313"}
        plugin.bkbase_v4_resources = {"clean_ready": True, "storages": {"replica": ref}}
        plugin.save(update_fields=["bkbase_v4_resources"])
        with mock.patch(
            "services.web.entry.init.deploy.PluginEtlHandler.create_or_update",
            return_value={"task_state": None, "resource_phase": "Pending", "ref": ref, "message": "raw-secret"},
        ):
            pending = self.init.plugins_pending([plugin])["plugin 313"]
        self.assertIn("副入库", pending)
        self.assertIn("Pending", pending)
        self.assertIn("replica_313", pending)
        self.assertNotIn("raw-secret", pending)

    def test_manual_snapshot_not_running_blocks_even_when_old_flow_marker_exists(self):
        plugin = self.plugin(401, PluginSceneChoices.EVENT)
        plugin.has_storage = True
        plugin.bkbase_v4_resources = {"ready": True}
        plugin.save()
        GlobalMetaConfig.set(
            DORIS_EVENT_PHYSICAL_TABLE_NAME_KEY,
            "events",
            config_level="namespace",
            instance_key=settings.DEFAULT_NAMESPACE,
        )
        with mock.patch.object(
            self.handler, "init_system_rule_audit", side_effect=AssertionError("manual snapshot missing")
        ):
            pending = self.init.rule_pending()["manual event snapshot"]
        self.assertIn("手工事件快照", pending)
        self.assertIn("本次检查未发起 Flow", pending)

    def test_default_flow_wait_distinguishes_local_claim_from_platform_receipt(self):
        plugin = self.plugin(314, PluginSceneChoices.EVENT)
        plugin.has_storage = True
        plugin.bkbase_v4_resources = {"ready": True}
        plugin.save()
        GlobalMetaConfig.set(
            DORIS_EVENT_PHYSICAL_TABLE_NAME_KEY,
            "audit.events",
            config_level="namespace",
            instance_key=settings.DEFAULT_NAMESPACE,
        )
        Snapshot.objects.create(
            system_id=get_builtin_asset_system_id(),
            resource_type_id=ResourceEnum.MANUAL_EVENT.id,
            status="running",
            bkbase_table_id="manual_rt",
            join_data_type="asset",
        )
        strategy = Strategy.objects.create(
            strategy_name="registered default flow",
            namespace=settings.DEFAULT_NAMESPACE,
            strategy_type=StrategyType.RULE,
            source=StrategySource.SYSTEM,
            status=StrategyStatusChoices.STARTING,
            configs={"data_source": {"rt_id": "manual_rt"}},
            backend_data={
                "bkbase_v4": {
                    "flow": {"kind": "Flow", "namespace": "audit", "name": "flow_314", "tenant": "tenant_a"},
                    "operation_id": "flow-op-314",
                    "operation": "create",
                },
            },
        )
        GlobalMetaConfig.set(INIT_SYSTEM_RULE_AUDIT_STRATEGY_ID_KEY, strategy.strategy_id)
        with mock.patch.object(self.handler, "init_system_rule_audit"):
            only_local = self.init.rule_pending()["default Flow"]
            strategy.backend_data["bkbase_v4"]["operation"] = "wait_running"
            strategy.save(update_record=False, update_fields=["backend_data"])
            accepted = self.init.rule_pending()["default Flow"]
        self.assertIn(f"strategy_id={strategy.strategy_id}", only_local)
        self.assertIn("Flow 受理未确认", only_local)
        self.assertNotIn("Flow 已发起", only_local)
        self.assertIn("Flow 已发起", accepted)
        self.assertIn("等待", accepted)
        self.assertIn("flow_314", accepted)

    def test_plugin_hard_error_is_raised_only_for_strict_caller(self):
        from services.web.databus.collector_plugin.handlers import PluginEtlHandler

        plugin = self.plugin(501, PluginSceneChoices.COLLECTOR)
        with mock.patch(
            "services.web.bkbase.clean._configure_plugin",
            side_effect=BKBaseResourceMappingError(message="synthetic API rejection"),
        ):
            self.assertIsNone(PluginEtlHandler(plugin=plugin).create_or_update())
            with self.assertRaises(BKBaseResourceMappingError):
                self.init.plugins_pending([plugin])

    def test_strict_asset_creation_error_is_propagated_without_changing_legacy(self):
        with mock.patch.object(self.handler, "_precheck_builtin_assets"), mock.patch(
            "services.web.entry.init.base.resource.databus.collector.toggle_join_data",
            side_effect=BKBaseResourceMappingError(message="synthetic 404"),
        ):
            self.handler.init_asset()
            with self.assertRaises(BKBaseResourceMappingError):
                self.handler.init_asset(strict=True)

    def test_v3_updates_each_plugin_once_per_finalize_while_waiting(self):
        plugins = [self.plugin(701, PluginSceneChoices.COLLECTOR), self.plugin(702, PluginSceneChoices.EVENT)]
        CollectorPlugin.objects.filter(pk__in=[p.pk for p in plugins]).update(has_storage=True)
        with override_settings(BKBASE_API_VERSION="v3"), mock.patch.object(
            self.init, "apply_deployment"
        ), mock.patch.multiple(
            self.handler, init_snapshot=mock.DEFAULT, init_system=mock.DEFAULT, init_asset=mock.DEFAULT
        ), mock.patch.object(
            self.init, "ensure_plugins", return_value=plugins
        ), mock.patch.object(
            PluginEtlHandler, "create_or_update", autospec=True, return_value=None
        ) as update, mock.patch.object(
            self.init, "assets_pending", side_effect=[{"asset": "waiting"}, {}, {}, {}]
        ), mock.patch.object(
            self.init, "rule_pending", side_effect=[{}, {"flow": "waiting"}, {}, {}]
        ), mock.patch(
            "services.web.entry.init.v4_wait.sleep"
        ):
            self.init.finalize()
            self.assertEqual([call.args[0].plugin.pk for call in update.call_args_list], [p.pk for p in plugins])
            self.init.finalize()
            self.assertEqual(update.call_count, 4)

    def test_legacy_flow_requires_unique_system_strategy_and_default_scene(self):
        plugin = self.plugin(703, PluginSceneChoices.EVENT)
        plugin.has_storage = True
        plugin.bkbase_v4_resources = {"ready": True}
        plugin.save()
        GlobalMetaConfig.set(
            DORIS_EVENT_PHYSICAL_TABLE_NAME_KEY,
            "audit.events",
            config_level="namespace",
            instance_key=settings.DEFAULT_NAMESPACE,
        )
        GlobalMetaConfig.set(INIT_SYSTEM_RULE_AUDIT_FINISHED_KEY, True)
        Snapshot.objects.create(
            system_id=get_builtin_asset_system_id(),
            resource_type_id=ResourceEnum.MANUAL_EVENT.id,
            status="running",
            bkbase_table_id="manual_rt",
            join_data_type="asset",
        )
        scene, _ = Scene.objects.get_or_create(name=DEFAULT_SCENE_NAME)
        params = dict(
            strategy_name="手动新建风险",
            namespace=settings.DEFAULT_NAMESPACE,
            strategy_type=StrategyType.RULE,
            source=StrategySource.SYSTEM,
            status=StrategyStatusChoices.RUNNING,
            configs={"data_source": {"rt_id": "manual_rt"}},
        )
        strategy = Strategy.objects.create(**params)
        binding = ResourceBinding.objects.create(
            resource_type=ResourceVisibilityType.STRATEGY,
            resource_id=str(strategy.pk),
            binding_type=BindingType.SCENE_BINDING,
        )

        def assert_unclaimed():
            with self.assertRaises(BKBaseResourceMappingError):
                self.init.rule_pending()
            self.assertIsNone(GlobalMetaConfig.get(INIT_SYSTEM_RULE_AUDIT_STRATEGY_ID_KEY, default=None))

        assert_unclaimed()
        ResourceBindingScene.objects.create(binding=binding, scene=scene)
        original = Strategy.objects.filter(pk=strategy.pk)
        original.update(source=StrategySource.USER)
        assert_unclaimed()
        original.update(source=StrategySource.SYSTEM, configs={"data_source": {"rt_id": "other"}})
        assert_unclaimed()
        original.update(configs=params["configs"])
        duplicate = Strategy.objects.create(**params)
        assert_unclaimed()
        Strategy.objects.filter(pk=duplicate.pk).update(configs={"data_source": {"rt_id": "different"}})
        self.assertEqual(self.init.rule_pending(), {})
        self.assertEqual(self.init.rule_pending(), {})
        self.assertEqual(GlobalMetaConfig.get(INIT_SYSTEM_RULE_AUDIT_STRATEGY_ID_KEY), strategy.pk)
        self.assertEqual(Strategy.objects.count(), 2)

    def test_finalize_resumes_same_binding_after_callback_ready(self):
        from apps.meta.utils.builtin_assets import BUILTIN_ASSET_RESOURCE_TYPES

        self.init.deployment.apply()
        for plugin_id, scene in ((601, PluginSceneChoices.COLLECTOR), (602, PluginSceneChoices.EVENT)):
            plugin = self.plugin(plugin_id, scene)
            plugin.has_storage = True
            plugin.bkbase_v4_resources = {"ready": True}
            plugin.save()
        GlobalMetaConfig.set(
            COLLECTOR_PLUGIN_ID, 601, config_level="namespace", instance_key=settings.DEFAULT_NAMESPACE
        )
        GlobalMetaConfig.set(
            DORIS_EVENT_PHYSICAL_TABLE_NAME_KEY,
            "events",
            config_level="namespace",
            instance_key=settings.DEFAULT_NAMESPACE,
        )
        for asset in BUILTIN_ASSET_RESOURCE_TYPES:
            Snapshot.objects.create(
                system_id=get_builtin_asset_system_id(),
                resource_type_id=asset.id,
                status="running",
                bkbase_table_id=f"rt_{asset.id}",
                join_data_type="asset",
            )
        strategy = Strategy.objects.create(
            strategy_name="registered default",
            namespace=settings.DEFAULT_NAMESPACE,
            strategy_type=StrategyType.RULE,
            source=StrategySource.SYSTEM,
            status=StrategyStatusChoices.STARTING,
            configs={"data_source": {"rt_id": f"rt_{ResourceEnum.MANUAL_EVENT.id}"}},
        )
        GlobalMetaConfig.set(INIT_SYSTEM_RULE_AUDIT_STRATEGY_ID_KEY, strategy.strategy_id)

        def worker_tick(_seconds):
            Strategy.objects.filter(pk=strategy.pk).update(status=StrategyStatusChoices.RUNNING)

        with mock.patch.object(self.handler, "init_snapshot"), mock.patch.object(
            self.handler, "init_system"
        ), mock.patch.object(self.handler, "init_asset"), mock.patch(
            "services.web.databus.collector_plugin.handlers.PluginEtlHandler.create_or_update",
            return_value={"task_state": "running"},
        ), mock.patch(
            "services.web.entry.init.v4_wait.sleep", side_effect=worker_tick
        ):
            self.init.finalize()
            self.init.finalize()
        self.assertEqual(
            list(CollectorPlugin.objects.order_by("collector_plugin_id").values_list("collector_plugin_id", flat=True)),
            [601, 602],
        )
        self.assertEqual(Strategy.objects.count(), 1)
        self.assertEqual(GlobalMetaConfig.get(INIT_SYSTEM_RULE_AUDIT_STRATEGY_ID_KEY), strategy.strategy_id)

    def test_strict_reuses_preparing_asset_without_acceptance_marker(self):
        Snapshot.objects.create(
            system_id=get_builtin_asset_system_id(),
            resource_type_id=ResourceEnum.RISK.id,
            status="preparing",
            join_data_type="asset",
        )

        def toggle(params):
            if params["resource_type_id"] == ResourceEnum.RISK.id:
                raise AssertionError("原资产仍在初始化，不得再次 toggle")

        with (
            self.assertLogs("app", level="INFO") as emitted,
            deploy_command(StringIO(), "deploy_init", "测试"),
            mock.patch.object(self.handler, "_precheck_builtin_assets"),
            mock.patch("services.web.entry.init.base.resource.databus.collector.toggle_join_data", side_effect=toggle),
        ):
            self.handler.init_asset(strict=True)
        output = "\n".join(emitted.output)
        self.assertIn("asset=risk", output)
        self.assertIn("沿用本地快照", output)
        self.assertNotIn("已确认就绪", output)
        self.assertEqual(Snapshot.objects.filter(resource_type_id=ResourceEnum.RISK.id).count(), 1)

    def test_first_collector_index_failure_rolls_back_local_plugin_binding(self):
        plugin_resource = type(resource.databus.collector_plugin.create_plugin)

        built = {
            "collector_plugin_name": "synthetic",
            "collector_plugin_name_en": "synthetic",
            "retention": 7,
            "allocation_min_days": 0,
            "storage_replies": 1,
            "storage_shards_nums": 1,
            "storage_shards_size": 1,
        }
        with mock.patch.object(plugin_resource, "build_in_config", return_value=built), mock.patch(
            "services.web.databus.collector_plugin.resources.api.bk_log.create_collector_plugin",
            return_value={"collector_plugin_id": 701, "collector_plugin_name": "synthetic"},
        ), mock.patch.object(plugin_resource, "replace_index_set", side_effect=RuntimeError("synthetic index failure")):
            with self.assertRaises(RuntimeError):
                self.init.ensure_plugins()
        self.assertFalse(CollectorPlugin.objects.filter(collector_plugin_id=701).exists())
        self.assertIsNone(
            GlobalMetaConfig.get(
                COLLECTOR_PLUGIN_ID, config_level="namespace", instance_key=settings.DEFAULT_NAMESPACE, default=None
            )
        )

    def test_bootstrap_explicit_snapshot_refs_skip_missing_redis_declaration(self):
        from services.web.entry.init.deploy import StrictSystemInit
        from services.web.entry.init.deploy_storage import validate_deployment

        ref = {"kind": "Redis", "tenant": "tenant_a", "namespace": "clusters", "name": "redis"}
        os.environ.pop("BKAPP_INIT_REDIS_CONFIG", None)
        with override_settings(
            BKBASE_V4_SYSTEM_SNAPSHOT_CREATE={kind: {"redis": ref} for kind in ("action", "resource_type")},
            SNAPSHOT_USERINFO_RESOURCE_URL="",
        ), mock.patch.object(self.handler, "init_redis", side_effect=AssertionError("无需注册额外 Redis")), mock.patch.object(
            self.handler, "init_standard_fields"
        ), mock.patch.object(
            self.handler, "init_global_meta_config"
        ):
            StrictSystemInit(self.handler, validate_deployment()).bootstrap()

    def test_strict_init_system_handles_errors_lock_contention_and_stale_flag(self):
        from apps.exceptions import ParamsNotValid
        from apps.meta.models import ResourceType, System
        from apps.meta.utils.builtin_assets import (
            BUILTIN_ASSET_RESOURCE_TYPES,
            get_builtin_asset_system_id,
        )
        from services.web.entry.constants import INIT_SYSTEM_FINISHED_KEY

        system_id = get_builtin_asset_system_id()
        # 1. 纯 V4 模式下，V3 失败不阻断，但主用 V4 失败必抛错且不打完成标记
        with override_settings(IAM_PERMISSION_BACKEND="v4"), mock.patch(
            "apps.meta.tasks.IAMV3SystemSyncer.sync_systems", side_effect=RuntimeError("no v3 gateway")
        ), mock.patch("apps.meta.tasks.IAMV4SystemSyncer.sync_systems", side_effect=RuntimeError("v4 down")):
            with self.assertRaises(RuntimeError):
                self.handler.init_system(strict=True)
        self.assertFalse(GlobalMetaConfig.get(INIT_SYSTEM_FINISHED_KEY, default=False))

        # 2. 互斥锁被占用且本地模型不全时，报错且不打完成标记
        fake_lock = mock.Mock(locked=True)
        with mock.patch("core.lock.CacheLock", return_value=fake_lock):
            with self.assertRaises(ParamsNotValid):
                self.handler.init_system(strict=True)
        self.assertFalse(GlobalMetaConfig.get(INIT_SYSTEM_FINISHED_KEY, default=False))

        # 3. 历史误打标但缺少内置模型时，strict 主动同步并在模型补齐后通过（同时容忍纯 V4 无 V3）
        GlobalMetaConfig.set(INIT_SYSTEM_FINISHED_KEY, True)

        def seed_builtin_models():
            System.objects.get_or_create(
                system_id=system_id,
                defaults={"namespace": settings.DEFAULT_NAMESPACE, "instance_id": system_id, "name": "audit"},
            )
            for asset in BUILTIN_ASSET_RESOURCE_TYPES:
                ResourceType.objects.get_or_create(
                    system_id=system_id,
                    resource_type_id=asset.id,
                    defaults={"unique_id": f"{system_id}:{asset.id}", "name": asset.id},
                )

        with override_settings(IAM_PERMISSION_BACKEND="v4"), mock.patch(
            "apps.meta.tasks.IAMV3SystemSyncer.sync_systems", side_effect=RuntimeError("no v3 gateway")
        ), mock.patch("apps.meta.tasks.IAMV4SystemSyncer.sync_systems", side_effect=seed_builtin_models), mock.patch(
            "apps.meta.tasks.IAMV4SystemSyncer.sync_system_infos"
        ), mock.patch(
            "apps.meta.tasks.IAMV4SystemSyncer.sync_resources_actions"
        ):
            self.handler.init_system(strict=True)
        self.assertTrue(GlobalMetaConfig.get(INIT_SYSTEM_FINISHED_KEY, default=False))
        self.assertTrue(self.handler._builtin_asset_models_ready(system_id))

    def test_v4_init_redis_checks_real_bound_state_despite_finished_flag(self):
        from services.web.entry.constants import INIT_REDIS_FISHED_KEY

        GlobalMetaConfig.set(INIT_REDIS_FISHED_KEY, True)
        with mock.patch.object(self.handler, "_init_redis") as register:
            self.handler.init_redis()
        register.assert_called_once()

    def test_asset_diagnosis_reports_failed_restore_dependency(self):
        from services.web.entry.init.deploy import _asset_diagnosis

        snapshot = mock.Mock(
            pk=9,
            system_id="bk-audit",
            resource_type_id="risk",
            bkbase_data_id=524293,
            status="failed",
            status_msg="Snapshot restore hdfs failed",
            bkbase_v4_resources={
                "clean_ready": True,
                "source_provision": {
                    "operation_id": "op_restore_1",
                    "stage": "clean_ready",
                    "handoff_ready": True,
                    "clean_step": {"accepted": True, "ref": {"name": "c_524293"}},
                },
            },
        )
        diagnosis = _asset_diagnosis(snapshot)
        self.assertIn("首次启动依赖 hdfs 回读确认 Failed", diagnosis)
