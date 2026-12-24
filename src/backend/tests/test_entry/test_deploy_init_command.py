"""正式部署入口始终严格，且只在一次发布调用中顺序执行两阶段。"""
import os
from io import StringIO
from types import SimpleNamespace
from unittest import mock

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase, TestCase, override_settings

from apps.meta.models import Field, GlobalMetaConfig
from apps.meta.utils.fields import STANDARD_FIELDS
from services.web.bkbase.exceptions import BKBaseResourceMappingError
from services.web.entry.constants import INIT_FIELDS_FINISHED_KEY
from services.web.entry.init.base import SystemInitHandler
from services.web.entry.init.deploy import StrictSystemInit
from services.web.entry.init.deploy_storage import validate_deployment
from services.web.entry.init.v4_wait import BKBaseV4InitTimeout
from services.web.risk.models import ProcessApplication
from tests.test_entry.test_deploy_storage import deployment_env


@override_settings(
    BKBASE_API_VERSION="v4",
    BKPAAS_MULTI_TENANT_MODE=True,
    AUDIT_INSTANCE_TENANT_ID="tenant_a",
    BK_TENANT_ID="tenant_a",
)
class DeployInitSummaryTests(SimpleTestCase):
    def test_formal_success_reports_entry_and_actual_completion(self):
        output = StringIO()
        with mock.patch("services.web.entry.management.commands.deploy_init.validate_deployment") as validate:
            with mock.patch.object(SystemInitHandler, "init_deployment") as initialize:
                call_command("deploy_init", stdout=output)
        initialize.assert_called_once_with(validate.return_value)
        lines = output.getvalue().splitlines()
        self.assertIn("deploy_init", lines[0])
        self.assertIn("tenant_a", lines[0])
        self.assertIn("BKBase=v4", lines[0])
        self.assertTrue(any(line.startswith("[部署初始化] 通过") for line in lines))
        self.assertIn("本次正式初始化已完成", lines[-1])

    def test_legacy_disabled_is_skipped_without_success_marker(self):
        output = StringIO()
        with mock.patch.dict(os.environ, {"BKAPP_INIT_SYSTEM": "false"}):
            call_command("init_system", stdout=output)
        summary = output.getvalue()
        self.assertIn("[部署初始化] 跳过", summary)
        self.assertIn("BKAPP_INIT_SYSTEM", summary)
        self.assertNotIn("[部署初始化] 通过", summary)

    def test_bootstrap_summary_does_not_claim_finalize_resource_readiness(self):
        output = StringIO()
        with mock.patch(
            "services.web.entry.management.commands.init_system.validate_deployment", return_value=object()
        ), mock.patch.object(StrictSystemInit, "bootstrap") as bootstrap, mock.patch.object(
            StrictSystemInit, "finalize"
        ) as finalize:
            call_command("init_system", "--strict", "--phase", "bootstrap", stdout=output)
        bootstrap.assert_called_once_with()
        finalize.assert_not_called()
        self.assertIn("尚未执行 finalize 资源就绪检查", output.getvalue())
        self.assertNotIn("已就绪", output.getvalue())

    def test_failed_bootstrap_reports_failing_step_without_copying_exception(self):
        output = StringIO()
        error = RuntimeError("synthetic opaque upstream response with secret password")
        deployment = SimpleNamespace(apply=mock.Mock())
        with mock.patch(
            "services.web.entry.management.commands.deploy_init.validate_deployment", return_value=deployment
        ), mock.patch.object(SystemInitHandler, "init_standard_fields", side_effect=error), mock.patch.object(
            StrictSystemInit, "finalize"
        ) as finalize:
            with self.assertRaises(RuntimeError) as caught:
                call_command("deploy_init", stdout=output)
        self.assertIs(caught.exception, error)
        finalize.assert_not_called()
        summary = output.getvalue()
        self.assertIn("[部署初始化] 失败", summary)
        self.assertIn("标准字段", summary)
        self.assertNotIn(str(error), summary)
        self.assertNotIn("[部署初始化] 通过", summary)

    def test_timeout_is_nonzero_and_summary_does_not_repeat_unknown_exception_text(self):
        output = StringIO()
        error = BKBaseV4InitTimeout("synthetic callback timeout with opaque exception data")
        with mock.patch("services.web.entry.management.commands.deploy_init.validate_deployment"), mock.patch.object(
            SystemInitHandler, "init_deployment", side_effect=error
        ):
            with self.assertRaisesRegex(CommandError, "synthetic callback timeout"):
                call_command("deploy_init", stdout=output)
        summary = output.getvalue()
        self.assertIn("[部署初始化] 等待超时", summary)
        self.assertNotIn(str(error), summary)
        self.assertNotIn("[部署初始化] 通过", summary)


@override_settings(
    BKBASE_API_VERSION="v4",
    IAM_PERMISSION_BACKEND="v4",
    BKAPP_ENABLE_ITSM_V4=True,
    BKPAAS_MULTI_TENANT_MODE=True,
    AUDIT_INSTANCE_TENANT_ID="tenant_a",
    BK_TENANT_ID="tenant_a",
    BKBASE_V4_TENANT="tenant_a",
    BKBASE_V4_NAMESPACE="audit",
    BKBASE_V4_STREAM_CLUSTER="stream/audit/primary",
    BKBASE_V4_BATCH_CLUSTER="batch/audit/primary",
    ASSET_RT_STORAGE_CLUSTER="hdfs",
)
class DeployInitCommandTests(TestCase):
    def setUp(self):
        self.env = deployment_env()
        self.enterContext(mock.patch.dict(os.environ, self.env))
        self.enterContext(
            mock.patch("requests.sessions.Session.request", side_effect=AssertionError("Unexpected HTTP"))
        )

    def _patch_finalize_deps(self, itsm_result=None):
        """让 finalize 真实执行，但把资源步骤替换为无副作用的替身。"""
        wait = mock.Mock()
        self.enterContext(mock.patch("services.web.entry.management.commands.deploy_init.validate_deployment"))
        self.enterContext(mock.patch("services.web.entry.init.v4_wait.V4InitWait.from_settings", return_value=wait))
        self.enterContext(mock.patch.object(StrictSystemInit, "bootstrap"))
        self.enterContext(mock.patch.object(StrictSystemInit, "apply_deployment"))
        self.enterContext(mock.patch.object(SystemInitHandler, "init_snapshot"))
        self.enterContext(mock.patch.object(SystemInitHandler, "init_system"))
        self.enterContext(mock.patch.object(SystemInitHandler, "init_asset"))
        self.enterContext(mock.patch.object(StrictSystemInit, "ensure_plugins", return_value={}))
        if itsm_result is not None:
            return self.enterContext(mock.patch.object(SystemInitHandler, "init_itsm_v4", return_value=itsm_result))
        return None

    def test_formal_deploy_imports_itsm_v4_migration_when_enabled(self):
        migrate = self._patch_finalize_deps(True)
        call_command("deploy_init")
        migrate.assert_called_once_with()

    @override_settings(BKAPP_ENABLE_ITSM_V4=False)
    def test_formal_deploy_skips_migration_when_v4_disabled(self):
        self._patch_finalize_deps()
        with mock.patch("services.web.entry.init.base.init_itsm_v4") as import_package:
            call_command("deploy_init")
        import_package.assert_not_called()

    def test_formal_deploy_blocks_release_when_migration_fails(self):
        output = StringIO()
        self._patch_finalize_deps(False)
        with self.assertRaisesRegex(CommandError, "迁移包导入未完成"):
            call_command("deploy_init", stdout=output)
        summary = output.getvalue()
        self.assertIn("[部署初始化] 失败", summary)
        self.assertNotIn("[部署初始化] 通过", summary)

    def test_formal_entry_is_strict_and_phases_run_once_in_order(self):
        os.environ.pop("BKAPP_INIT_SYSTEM", None)
        calls = []
        wait = object()

        def validate(*, allow_unset_init_system=False):
            calls.append(("validate", allow_unset_init_system))
            return validate_deployment(allow_unset_init_system=allow_unset_init_system)

        def bootstrap(runner):
            calls.append(("bootstrap", runner))

        def finalize(runner):
            calls.append(("finalize", runner))

        with mock.patch(
            "services.web.entry.management.commands.deploy_init.validate_deployment", side_effect=validate
        ), mock.patch(
            "services.web.entry.init.v4_wait.V4InitWait.from_settings", return_value=wait
        ) as make_wait, mock.patch.object(
            StrictSystemInit, "bootstrap", autospec=True, side_effect=bootstrap
        ), mock.patch.object(
            StrictSystemInit, "finalize", autospec=True, side_effect=finalize
        ), mock.patch.object(
            SystemInitHandler, "init", side_effect=AssertionError("legacy init")
        ):
            call_command("deploy_init")

        self.assertEqual(calls[0], ("validate", True))
        self.assertEqual([item[0] for item in calls], ["validate", "bootstrap", "finalize"])
        self.assertIs(calls[1][1], calls[2][1])
        self.assertEqual(calls[1][1].wait, wait)
        make_wait.assert_called_once_with()

    def test_formal_bootstrap_with_itsm_v4_needs_no_package_or_sops_declaration(self):
        os.environ.pop("BKAPP_INIT_ITSM_APPROVAL_CONFIG", None)
        existing = ProcessApplication.objects.create(
            uniq_id="11111111-1111-4111-8111-111111111111",
            name="existing package",
            sops_template_id=7,
            approve_service_id="existing-workflow",
            approve_config={"risk_level": {"value": "high"}},
        )
        with mock.patch.object(SystemInitHandler, "init_standard_fields"), mock.patch.object(
            SystemInitHandler, "init_redis"
        ), mock.patch.object(SystemInitHandler, "init_global_meta_config"), mock.patch.object(
            StrictSystemInit, "finalize"
        ):
            call_command("deploy_init")

        existing.refresh_from_db()
        self.assertEqual(ProcessApplication.objects.count(), 1)
        self.assertEqual(existing.name, "existing package")
        self.assertEqual(existing.sops_template_id, 7)
        self.assertEqual(existing.approve_service_id, "existing-workflow")
        self.assertEqual(existing.approve_config, {"risk_level": {"value": "high"}})

    def test_v4_requires_tenant_alignment_and_both_compute_clusters(self):
        failures = (
            ({"AUDIT_INSTANCE_TENANT_ID": ""}, "BKAPP_AUDIT_INSTANCE_TENANT_ID"),
            ({"BKBASE_V4_TENANT": "other"}, "BKAPP_BKBASE_V4_TENANT"),
            ({"BKBASE_V4_NAMESPACE": ""}, "BKAPP_BKBASE_V4_NAMESPACE"),
            ({"BKBASE_V4_STREAM_CLUSTER": ""}, "BKAPP_BKBASE_V4_STREAM_CLUSTER"),
            ({"BKBASE_V4_BATCH_CLUSTER": ""}, "BKAPP_BKBASE_V4_BATCH_CLUSTER"),
        )
        for settings_overrides, field in failures:
            with self.subTest(field=field), override_settings(**settings_overrides):
                with self.assertRaisesRegex(BKBaseResourceMappingError, field):
                    validate_deployment(allow_unset_init_system=True)

        # 单租户开启 BKBase V4 不要求实例租户绑定，但仍校验命名空间与实时/离线双集群。
        with override_settings(BKPAAS_MULTI_TENANT_MODE=False, AUDIT_INSTANCE_TENANT_ID=""):
            deployment = validate_deployment(allow_unset_init_system=True)
            self.assertTrue(deployment.v4)

        deployment = validate_deployment(allow_unset_init_system=True)
        self.assertTrue(deployment.v4)

    def test_init_standard_fields_replaces_builtin_fields_atomically(self):
        GlobalMetaConfig.set(INIT_FIELDS_FINISHED_KEY, False)
        Field.objects.filter(is_built_in=True).delete()
        Field.objects.create(
            field_name="legacy_builtin_field",
            field_type="string",
            alias_name="legacy",
            is_built_in=True,
        )
        with mock.patch.object(Field.objects, "bulk_create", side_effect=RuntimeError("db write failed")):
            with self.assertRaisesRegex(RuntimeError, "db write failed"):
                SystemInitHandler().init_standard_fields()
        self.assertTrue(Field.objects.filter(field_name="legacy_builtin_field", is_built_in=True).exists())
        self.assertFalse(GlobalMetaConfig.get(INIT_FIELDS_FINISHED_KEY, default=False))

        SystemInitHandler().init_standard_fields()
        self.assertFalse(Field.objects.filter(field_name="legacy_builtin_field", is_built_in=True).exists())
        self.assertEqual(Field.objects.filter(is_built_in=True).count(), len(STANDARD_FIELDS))
        self.assertTrue(GlobalMetaConfig.get(INIT_FIELDS_FINISHED_KEY, default=False))

    def test_bootstrap_does_not_wait_for_its_own_callback(self):
        wait = mock.Mock()
        deployment = SimpleNamespace(apply=mock.Mock(), redis=[{}])
        handler = mock.Mock()
        StrictSystemInit(handler, deployment, wait=wait).bootstrap()

        handler.init_redis.assert_called_once_with(v4_wait=wait)
        handler.init_snapshot.assert_not_called()
        handler.init_system.assert_not_called()
        handler.init_asset.assert_not_called()
        wait.until_ready.assert_not_called()

    def test_legacy_v3_bootstrap_does_not_construct_v4_wait(self):
        deployment = SimpleNamespace(apply=mock.Mock(), redis=[])
        with override_settings(BKBASE_API_VERSION="v3", BKBASE_V4_INIT_TIMEOUT_SECONDS=""), mock.patch(
            "services.web.entry.init.v4_wait.V4InitWait.from_settings",
            side_effect=AssertionError("V3 must not read the V4 wait setting"),
        ), mock.patch.object(SystemInitHandler, "init_standard_fields"), mock.patch.object(
            SystemInitHandler, "init_es"
        ), mock.patch.object(
            SystemInitHandler, "init_doris"
        ), mock.patch.object(
            SystemInitHandler, "init_redis"
        ), mock.patch.object(
            SystemInitHandler, "init_global_meta_config"
        ):
            SystemInitHandler().init_strict("bootstrap", deployment)

        runner = StrictSystemInit(mock.Mock(), deployment)
        with override_settings(BKBASE_API_VERSION="v3", BKBASE_V4_INIT_TIMEOUT_SECONDS=""), mock.patch(
            "services.web.entry.init.v4_wait.V4InitWait.from_settings",
            side_effect=AssertionError("V3 finalize must not read the V4 wait setting"),
        ), mock.patch.object(runner, "ensure_plugins", return_value=[]), mock.patch.object(
            runner, "plugin_retry_candidates", return_value={}
        ), mock.patch.object(
            runner, "plugins_pending", return_value={}
        ), mock.patch.object(
            runner, "assets_pending", return_value={}
        ), mock.patch.object(
            runner, "rule_pending", return_value={}
        ):
            runner.finalize()

    def test_sync_apigw_strict_rejects_missing_release_settings_while_legacy_skips(self):
        with override_settings(
            BKAUDIT_API_HOST="", BKAUDIT_API_STAG_HOST="", BKAUDIT_API_RELEASE_STAGES=[]
        ), mock.patch("services.web.entry.management.commands.sync_apigw.call_command") as run_cmd:
            call_command("sync_apigw")
            run_cmd.assert_not_called()
            with self.assertRaisesRegex(CommandError, "BKAUDIT_API_HOST"):
                call_command("sync_apigw", "--strict")
            run_cmd.assert_not_called()

    def test_finalize_failure_or_timeout_is_nonzero(self):
        deployment = object()
        errors = (
            BKBaseV4InitTimeout("synthetic callback timeout"),
            BKBaseResourceMappingError(message="synthetic platform rejection"),
        )
        with mock.patch(
            "services.web.entry.management.commands.deploy_init.validate_deployment", return_value=deployment
        ), mock.patch.object(StrictSystemInit, "bootstrap"), mock.patch.object(
            StrictSystemInit, "finalize", side_effect=errors[0]
        ):
            with self.assertRaisesRegex(CommandError, "synthetic callback timeout"):
                call_command("deploy_init")

        with mock.patch(
            "services.web.entry.management.commands.deploy_init.validate_deployment", return_value=deployment
        ), mock.patch.object(StrictSystemInit, "bootstrap"), mock.patch.object(
            StrictSystemInit, "finalize", side_effect=errors[1]
        ):
            with self.assertRaisesRegex(CommandError, "synthetic platform rejection"):
                call_command("deploy_init")

    def test_legacy_init_and_v3_do_not_use_v4_configuration(self):
        os.environ["BKAPP_INIT_SYSTEM"] = "false"
        with mock.patch.object(SystemInitHandler, "init", return_value=True) as legacy:
            call_command("init_system")
        legacy.assert_called_once_with()

        os.environ.update(deployment_env(version="v3"))
        os.environ.pop("BKAPP_INIT_BKBASE_V4_CONFIG", None)
        with override_settings(
            BKBASE_API_VERSION="v3",
            IAM_PERMISSION_BACKEND="v3",
            BKAPP_ENABLE_ITSM_V4=False,
            BKPAAS_MULTI_TENANT_MODE=False,
        ), mock.patch.object(StrictSystemInit, "bootstrap"), mock.patch.object(StrictSystemInit, "finalize"):
            call_command("deploy_init")

    def test_formal_entry_does_not_skip_disabled_init(self):
        os.environ["BKAPP_INIT_SYSTEM"] = "false"
        with mock.patch.object(StrictSystemInit, "bootstrap") as bootstrap, mock.patch.object(
            StrictSystemInit, "finalize"
        ) as finalize:
            with self.assertRaisesRegex(CommandError, "BKAPP_INIT_SYSTEM"):
                call_command("deploy_init")
        bootstrap.assert_not_called()
        finalize.assert_not_called()
