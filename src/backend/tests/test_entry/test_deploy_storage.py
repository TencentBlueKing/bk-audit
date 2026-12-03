"""严格部署输入只在显式入口生效，不探测三方平台。"""
import json
import os
from copy import deepcopy
from io import StringIO
from unittest import mock

from django.core.exceptions import ImproperlyConfigured
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase, TestCase, override_settings

from apps.meta.models import GlobalMetaConfig, Namespace
from services.web.bkbase.exceptions import BKBaseResourceMappingError
from services.web.risk.models import ProcessApplication


def deployment_env(version="v4"):
    """测试声明均为合成值，不包含现场资源。"""

    def ref(kind, name):
        return {"kind": kind, "tenant": "tenant_a", "namespace": "clusters", "name": name}

    storages = {
        kind: {"cluster_id": name, **({"ref": ref(ref_kind, name)} if version == "v4" else {})}
        for kind, ref_kind, name in (("kafka", "Kafka", "queue"), ("hdfs", "Hdfs", "hdfs"))
    }
    return {
        "BKAPP_INIT_SYSTEM": "true",
        "BKAPP_INIT_STRATEGY_STORAGE_CONFIG": json.dumps({"default": storages}),
        "BKAPP_INIT_KAFKA_CONFIG": json.dumps({"bootstrap_servers": ["kafka.example:9092"], "group_id": "audit"}),
        "BKAPP_INIT_ES_CONFIG": json.dumps(
            [
                {
                    "namespace": "default",
                    "pre_defined": True,
                    "pre_defined_extra_config": {"cluster_id": 11, "bkbase_cluster_id": "es"},
                }
            ]
        ),
        "BKAPP_INIT_DORIS_CONFIG": json.dumps(
            [
                {
                    "namespace": "default",
                    "pre_defined": True,
                    "pre_defined_extra_config": {"bkbase_cluster_id": "doris"},
                }
            ]
        ),
        "BKAPP_INIT_REDIS_CONFIG": json.dumps(
            [
                {
                    "namespace": "default",
                    "redis_name_en": "redis",
                    "redis_name": "redis",
                    "version": "6",
                    "connection_info": {"host": "redis.example", "port": 6379, "password": "synthetic"},
                }
            ]
        ),
        "BKAPP_INIT_BKBASE_V4_CONFIG": json.dumps(
            {
                "default": {
                    "storage_refs": {
                        "es": {"es": ref("ElasticSearch", "es")},
                        "doris": {"doris": ref("Doris", "doris")},
                    },
                    "flow_config": {"operation_config": {}, "doris_databases": {"doris": "audit_events"}},
                }
            }
        ),
    }


@override_settings(
    BKBASE_API_VERSION="v4",
    BKBASE_V4_TENANT="tenant_a",
    BKBASE_V4_NAMESPACE="audit",
    BKBASE_V4_STREAM_CLUSTER="StreamCluster/audit/primary",
    BKBASE_V4_BATCH_CLUSTER="BatchCluster/audit/primary",
    ASSET_RT_STORAGE_CLUSTER="hdfs",
    BKAPP_ENABLE_ITSM_V4=False,
)
class StrictDeployPreflightTests(SimpleTestCase):
    def setUp(self):
        self.env = deployment_env()
        self.enterContext(mock.patch.dict(os.environ, self.env))
        self.enterContext(
            mock.patch("requests.sessions.Session.request", side_effect=AssertionError("Unexpected HTTP"))
        )

    def test_check_only_does_not_read_db_or_call_platform(self):
        output = StringIO()
        with self.assertLogs("app", level="INFO") as captured:
            call_command("init_system", strict=True, check_only=True, stdout=output)
        summary = output.getvalue()
        self.assertIn("[部署预检] 通过", summary)
        self.assertIn("仅校验声明，未验证平台资源", summary)
        self.assertNotIn("已就绪", summary)
        log = "\n".join(captured.output)
        for label in ("Kafka/HDFS 写端", "Kafka 消费端", "BKAPP_BKBASE_V4_STREAM_CLUSTER", "BKAPP_BKBASE_V4_BATCH_CLUSTER"):
            self.assertIn(label, log)
        self.assertNotIn("kafka.example:9092", log)

    def test_first_install_missing_es_mapping_reports_bkbase_key_and_not_raw_declaration(self):
        config = json.loads(self.env["BKAPP_INIT_BKBASE_V4_CONFIG"])
        config["default"]["storage_refs"]["es"] = {}
        config["default"]["flow_config"]["operation_config"]["password"] = "synthetic-raw-declaration-password"
        os.environ["BKAPP_INIT_BKBASE_V4_CONFIG"] = json.dumps(config)
        output = StringIO()
        with self.assertRaises(CommandError):
            call_command("init_system", "--strict", "--check-only", "--first-install", stdout=output)
        summary = output.getvalue()
        for label in (
            "[部署预检] 失败",
            "BKAPP_INIT_BKBASE_V4_CONFIG",
            "space=default",
            "field=storage_refs.es.es",
            "缺少 ES Ref 映射",
            "未访问平台",
        ):
            self.assertIn(label, summary)
        self.assertNotIn("synthetic-raw-declaration-password", summary)
        self.assertNotIn(os.environ["BKAPP_INIT_BKBASE_V4_CONFIG"], summary)

    def test_es_ref_mismatch_distinguishes_kind_from_tenant_without_echoing_ref(self):
        for field, value, reason in (
            ("kind", "synthetic-wrong-es-kind", "Ref 类型不符"),
            ("tenant", "synthetic-wrong-es-tenant", "Ref 租户不符"),
        ):
            with self.subTest(field=field):
                config = json.loads(self.env["BKAPP_INIT_BKBASE_V4_CONFIG"])
                config["default"]["storage_refs"]["es"]["es"][field] = value
                os.environ["BKAPP_INIT_BKBASE_V4_CONFIG"] = json.dumps(config)
                output = StringIO()
                with self.assertRaises(CommandError):
                    call_command("init_system", "--strict", "--check-only", stdout=output)
                summary = output.getvalue()
                for label in ("BKAPP_INIT_BKBASE_V4_CONFIG", "space=default", "field=storage_refs.es.es", reason):
                    self.assertIn(label, summary)
                self.assertNotIn(value, summary)

    def test_invalid_json_summary_names_variable_without_changing_original_exception_type(self):
        raw = '{"password":"synthetic-malformed-json-password"'
        os.environ["BKAPP_INIT_ES_CONFIG"] = raw
        output = StringIO()
        with self.assertRaises(ImproperlyConfigured):
            call_command("init_system", "--strict", "--check-only", stdout=output)
        summary = output.getvalue()
        for label in ("BKAPP_INIT_ES_CONFIG", "JSON 格式错误", "未访问平台"):
            self.assertIn(label, summary)
        self.assertNotIn("synthetic-malformed-json-password", summary)

    def test_first_install_success_explains_doris_ref_name_and_redis_requirement(self):
        output = StringIO()
        with self.assertLogs("app", level="INFO") as captured:
            call_command("init_system", "--strict", "--check-only", "--first-install", stdout=output)
        self.assertIn("首装检查", output.getvalue())
        log = "\n".join(captured.output)
        for label in ("BKLog ID=11", "BKBase ID=es", "Ref.name=doris", "Redis 兜底", "需要"):
            self.assertIn(label, log)
        self.assertNotIn("redis.example", log)

    def test_first_install_requires_database_for_actual_event_doris_ref_name(self):
        for databases in (None, {}, {"doris": ""}, {"doris": "  "}, {"doris": 1}, {"cluster_alias": "audit"}):
            with self.subTest(databases=databases):
                config = json.loads(self.env["BKAPP_INIT_BKBASE_V4_CONFIG"])
                config["default"]["flow_config"]["doris_databases"] = databases
                os.environ["BKAPP_INIT_BKBASE_V4_CONFIG"] = json.dumps(config)
                with self.assertRaisesRegex(CommandError, r"flow_config\.doris_databases\.doris"):
                    call_command("init_system", "--strict", "--check-only", "--first-install")
                call_command("init_system", strict=True, check_only=True)

    def test_first_install_uses_ref_name_not_local_cluster_alias_for_database(self):
        config = json.loads(self.env["BKAPP_INIT_BKBASE_V4_CONFIG"])
        config["default"]["storage_refs"]["doris"]["doris"]["name"] = "actual-doris"
        config["default"]["flow_config"]["doris_databases"] = {"actual-doris": "events"}
        os.environ["BKAPP_INIT_BKBASE_V4_CONFIG"] = json.dumps(config)
        call_command("init_system", "--strict", "--check-only", "--first-install")

    def test_first_install_requires_event_database_only_in_event_space(self):
        strategy = json.loads(self.env["BKAPP_INIT_STRATEGY_STORAGE_CONFIG"])
        strategy["other"] = deepcopy(strategy["default"])
        os.environ["BKAPP_INIT_STRATEGY_STORAGE_CONFIG"] = json.dumps(strategy)
        for env in ("BKAPP_INIT_ES_CONFIG", "BKAPP_INIT_DORIS_CONFIG"):
            values = json.loads(self.env[env])
            values.append({**deepcopy(values[0]), "namespace": "other"})
            os.environ[env] = json.dumps(values)
        config = json.loads(self.env["BKAPP_INIT_BKBASE_V4_CONFIG"])
        config["other"] = deepcopy(config["default"])
        config["other"]["flow_config"].pop("doris_databases")
        os.environ["BKAPP_INIT_BKBASE_V4_CONFIG"] = json.dumps(config)
        call_command("init_system", "--strict", "--check-only", "--first-install")

    def test_first_install_requires_refs_in_declaration_before_db(self):
        for kind, cluster_id in (("es", "es"), ("doris", "doris"), ("hdfs", "asset-hdfs")):
            with self.subTest(kind=kind), override_settings(
                ASSET_RT_STORAGE_CLUSTER="asset-hdfs" if kind == "hdfs" else "hdfs"
            ):
                config = json.loads(self.env["BKAPP_INIT_BKBASE_V4_CONFIG"])
                config["default"]["storage_refs"].pop(kind, None)
                os.environ["BKAPP_INIT_BKBASE_V4_CONFIG"] = json.dumps(config)
                with self.assertRaisesRegex(CommandError, rf"space=default, field=storage_refs\.{kind}\.{cluster_id}"):
                    call_command("init_system", "--strict", "--check-only", "--first-install")
                # 常规预检不查库，允许后续阶段复用原绑定。
                call_command("init_system", strict=True, check_only=True)

    def test_first_install_reuses_strategy_hdfs_ref(self):
        call_command("init_system", "--strict", "--check-only", "--first-install")

    def test_first_install_accepts_independent_asset_hdfs_ref(self):
        config = json.loads(self.env["BKAPP_INIT_BKBASE_V4_CONFIG"])
        config["default"]["storage_refs"]["hdfs"] = {
            "asset-hdfs": {"kind": "Hdfs", "tenant": "tenant_a", "namespace": "clusters", "name": "asset-hdfs"}
        }
        os.environ["BKAPP_INIT_BKBASE_V4_CONFIG"] = json.dumps(config)
        with override_settings(ASSET_RT_STORAGE_CLUSTER="asset-hdfs"):
            call_command("init_system", "--strict", "--check-only", "--first-install")

    def test_first_install_uses_stream_environment_without_operation_config(self):
        config = json.loads(self.env["BKAPP_INIT_BKBASE_V4_CONFIG"])
        del config["default"]["flow_config"]["operation_config"]
        os.environ["BKAPP_INIT_BKBASE_V4_CONFIG"] = json.dumps(config)
        call_command("init_system", "--strict", "--check-only", "--first-install")

    def test_v4_requires_both_compute_clusters_on_every_strict_check(self):
        for setting, env in (
            ("BKBASE_V4_STREAM_CLUSTER", "BKAPP_BKBASE_V4_STREAM_CLUSTER"),
            ("BKBASE_V4_BATCH_CLUSTER", "BKAPP_BKBASE_V4_BATCH_CLUSTER"),
        ):
            with self.subTest(env=env), override_settings(**{setting: ""}):
                with self.assertRaisesRegex(CommandError, env):
                    call_command("init_system", "--strict", "--check-only")
                with self.assertRaisesRegex(CommandError, env):
                    call_command("init_system", "--strict", "--check-only", "--first-install")

    @override_settings(BKBASE_V4_STREAM_CLUSTER="")
    def test_first_install_rejects_declared_legacy_stream_cluster_without_environment(self):
        config = json.loads(self.env["BKAPP_INIT_BKBASE_V4_CONFIG"])
        config["default"]["flow_config"]["operation_config"]["stream_sql_deploy_config"] = {
            "cluster": "StreamCluster/audit/legacy"
        }
        os.environ["BKAPP_INIT_BKBASE_V4_CONFIG"] = json.dumps(config)
        with self.assertRaisesRegex(CommandError, "BKAPP_BKBASE_V4_STREAM_CLUSTER"):
            call_command("init_system", "--strict", "--check-only", "--first-install")

    def test_first_install_flag_cannot_run_initialization_phase(self):
        with self.assertRaisesRegex(CommandError, "--first-install requires --strict --check-only"):
            call_command("init_system", "--strict", "--phase", "bootstrap", "--first-install")

    def test_strict_rejects_missing_kafka_or_hdfs_before_write(self):
        for version in ("v3", "v4"):
            for storage in ("kafka", "hdfs"):
                for value in (None, {}, {"cluster_id": ""}):
                    config = json.loads(deployment_env(version)["BKAPP_INIT_STRATEGY_STORAGE_CONFIG"])
                    if value is None:
                        config["default"].pop(storage)
                    else:
                        config["default"][storage] = value
                    with self.subTest(version=version, storage=storage, value=value), override_settings(
                        BKBASE_API_VERSION=version
                    ):
                        os.environ["BKAPP_INIT_STRATEGY_STORAGE_CONFIG"] = json.dumps(config)
                        with self.assertRaises(CommandError) as caught:
                            call_command("init_system", strict=True, check_only=True)
                        self.assertIn("BKAPP_INIT_STRATEGY_STORAGE_CONFIG", str(caught.exception))
                        self.assertIn(storage, str(caught.exception))

    def test_strict_v4_rejects_managed_es_before_write(self):
        os.environ["BKAPP_INIT_ES_CONFIG"] = json.dumps([{"namespace": "default", "pre_defined": False}])
        with self.assertRaises(CommandError) as caught:
            call_command("init_system", strict=True, check_only=True)
        self.assertIn("BKAPP_INIT_ES_CONFIG", str(caught.exception))

    def test_strict_disabled_fails_but_legacy_still_skips(self):
        os.environ["BKAPP_INIT_SYSTEM"] = "false"
        with self.assertRaises(CommandError):
            call_command("init_system", strict=True, check_only=True)
        call_command("init_system")

    def test_wrong_tenant_and_consumer_protocol_missing_fields_are_rejected(self):
        mapping = json.loads(self.env["BKAPP_INIT_BKBASE_V4_CONFIG"])
        mapping["default"]["storage_refs"]["es"]["es"]["tenant"] = "other"
        os.environ["BKAPP_INIT_BKBASE_V4_CONFIG"] = json.dumps(mapping)
        with self.assertRaises(CommandError):
            call_command("init_system", strict=True, check_only=True)
        os.environ["BKAPP_INIT_BKBASE_V4_CONFIG"] = self.env["BKAPP_INIT_BKBASE_V4_CONFIG"]
        os.environ["BKAPP_INIT_KAFKA_CONFIG"] = json.dumps(
            {"bootstrap_servers": "kafka.example:9092", "group_id": "audit", "security_protocol": "SASL_PLAINTEXT"}
        )
        with self.assertRaises(CommandError) as caught:
            call_command("init_system", strict=True, check_only=True)
        self.assertIn("BKAPP_INIT_KAFKA_CONFIG", str(caught.exception))

    def test_strict_v4_write_refs_and_supplemental_ref_fields_are_required(self):
        original = deployment_env()
        for kind in ("kafka", "hdfs"):
            config = json.loads(original["BKAPP_INIT_STRATEGY_STORAGE_CONFIG"])
            config["default"][kind].pop("ref")
            os.environ["BKAPP_INIT_STRATEGY_STORAGE_CONFIG"] = json.dumps(config)
            with self.assertRaises(CommandError):
                call_command("init_system", strict=True, check_only=True)
        os.environ.update(original)
        for value in (None, 1, "", " "):
            config = json.loads(original["BKAPP_INIT_BKBASE_V4_CONFIG"])
            config["default"]["storage_refs"]["es"]["es"]["name"] = value
            os.environ["BKAPP_INIT_BKBASE_V4_CONFIG"] = json.dumps(config)
            with self.assertRaises(CommandError):
                call_command("init_system", strict=True, check_only=True)

    def test_redis_outside_declared_spaces_are_rejected(self):
        redis = json.loads(self.env["BKAPP_INIT_REDIS_CONFIG"])
        redis[0]["namespace"] = "outside"
        os.environ["BKAPP_INIT_REDIS_CONFIG"] = json.dumps(redis)
        with self.assertRaises(CommandError) as caught:
            call_command("init_system", strict=True, check_only=True)
        self.assertIn("BKAPP_INIT_REDIS_CONFIG", str(caught.exception))

    def test_explicit_snapshot_redis_refs_do_not_require_default_candidate(self):
        # 非默认审计空间可登记 Redis；当前 IAM 快照使用明确 Ref 时不要求额外造一个 default 候选。
        config = json.loads(self.env["BKAPP_INIT_STRATEGY_STORAGE_CONFIG"])
        config["other"] = deepcopy(config["default"])
        os.environ["BKAPP_INIT_STRATEGY_STORAGE_CONFIG"] = json.dumps(config)
        for env in ("BKAPP_INIT_ES_CONFIG", "BKAPP_INIT_DORIS_CONFIG"):
            values = json.loads(self.env[env])
            values.append({**deepcopy(values[0]), "namespace": "other"})
            os.environ[env] = json.dumps(values)
        v4 = json.loads(self.env["BKAPP_INIT_BKBASE_V4_CONFIG"])
        v4["other"] = deepcopy(v4["default"])
        os.environ["BKAPP_INIT_BKBASE_V4_CONFIG"] = json.dumps(v4)
        redis = json.loads(self.env["BKAPP_INIT_REDIS_CONFIG"])
        redis[0]["namespace"] = "other"
        os.environ["BKAPP_INIT_REDIS_CONFIG"] = json.dumps(redis)
        # Static preflight cannot inspect persisted registrations and therefore does not
        # require a candidate that may only be needed by a new snapshot.
        call_command("init_system", strict=True, check_only=True)
        ref = {"kind": "Redis", "tenant": "tenant_a", "namespace": "clusters", "name": "redis"}
        with override_settings(
            BKBASE_V4_SYSTEM_SNAPSHOT_CREATE={"action": {"redis": ref}, "resource_type": {"redis": ref}},
            SNAPSHOT_USERINFO_RESOURCE_URL="",
        ):
            call_command("init_system", strict=True, check_only=True)
            os.environ["BKAPP_INIT_REDIS_CONFIG"] = "[]"
            call_command("init_system", strict=True, check_only=True)
        with override_settings(
            BKBASE_V4_SYSTEM_SNAPSHOT_CREATE={"action": {"redis": ref}, "resource_type": {"redis": ref}},
            SNAPSHOT_USERINFO_RESOURCE_URL="https://users.example",
        ):
            call_command("init_system", strict=True, check_only=True)
            with self.assertRaises(CommandError):
                call_command("init_system", "--strict", "--check-only", "--first-install")
        with override_settings(
            BKBASE_V4_SYSTEM_SNAPSHOT_CREATE={kind: {"redis": ref} for kind in ("action", "resource_type", "user")},
            SNAPSHOT_USERINFO_RESOURCE_URL="https://users.example",
        ):
            call_command("init_system", strict=True, check_only=True)

    def test_v3_multiple_redis_declarations_still_allowed(self):
        redis = json.loads(self.env["BKAPP_INIT_REDIS_CONFIG"])
        redis.append({**deepcopy(redis[0]), "redis_name_en": "redis_two"})
        os.environ.update(deployment_env("v3"))
        os.environ["BKAPP_INIT_REDIS_CONFIG"] = json.dumps(redis)
        with override_settings(BKBASE_API_VERSION="v3"):
            call_command("init_system", strict=True, check_only=True)

    def test_explicit_snapshot_redis_ref_from_another_tenant_is_rejected(self):
        ref = {"kind": "Redis", "tenant": "other", "namespace": "audit", "name": "redis"}
        with override_settings(BKBASE_V4_SYSTEM_SNAPSHOT_CREATE={"action": {"redis": ref}}):
            with self.assertRaisesRegex(CommandError, "BKAPP_BKBASE_V4_SYSTEM_SNAPSHOT_CREATE"):
                call_command("init_system", strict=True, check_only=True)

    def test_malformed_snapshot_create_json_reports_config_root_without_echoing_raw(self):
        raw = '{"action":{"password":"synthetic-snapshot-json-secret"}'
        output = StringIO()
        with override_settings(BKBASE_V4_SYSTEM_SNAPSHOT_CREATE=raw), self.assertRaises(CommandError) as caught:
            call_command("init_system", strict=True, check_only=True, stdout=output)
        summary = output.getvalue()
        self.assertIn("BKAPP_BKBASE_V4_SYSTEM_SNAPSHOT_CREATE", summary)
        self.assertIn("field=root", summary)
        self.assertIn("JSON 格式错误", summary)
        self.assertNotIn("action.redis", summary)
        self.assertNotIn("synthetic-snapshot-json-secret", summary + str(caught.exception))

    def test_snapshot_create_shape_error_reports_whole_declaration(self):
        for value in ([], {"action": []}):
            with self.subTest(value=value), override_settings(BKBASE_V4_SYSTEM_SNAPSHOT_CREATE=value):
                output = StringIO()
                with self.assertRaises(CommandError):
                    call_command("init_system", strict=True, check_only=True, stdout=output)
                summary = output.getvalue()
                self.assertIn("BKAPP_BKBASE_V4_SYSTEM_SNAPSHOT_CREATE", summary)
                self.assertIn("field=declaration", summary)
                self.assertIn("系统快照创建声明无效", summary)
                self.assertNotIn("action.redis", summary)
                self.assertNotIn("JSON 格式错误", summary)

    def test_first_install_requires_redis_fallback_candidate(self):
        os.environ["BKAPP_INIT_REDIS_CONFIG"] = "[]"
        with self.assertRaisesRegex(CommandError, "unique Redis fallback candidate"):
            call_command("init_system", "--strict", "--check-only", "--first-install")


@override_settings(
    BKBASE_API_VERSION="v4",
    BKBASE_V4_TENANT="tenant_a",
    BKBASE_V4_NAMESPACE="audit",
    BKBASE_V4_STREAM_CLUSTER="StreamCluster/audit/primary",
    BKBASE_V4_BATCH_CLUSTER="BatchCluster/audit/primary",
    ASSET_RT_STORAGE_CLUSTER="hdfs",
    BKAPP_ENABLE_ITSM_V4=False,
)
class DeployStorageImportTests(TestCase):
    def setUp(self):
        self.enterContext(mock.patch.dict(os.environ, deployment_env()))
        self.enterContext(
            mock.patch("requests.sessions.Session.request", side_effect=AssertionError("Unexpected HTTP"))
        )

    def apply(self):
        from services.web.entry.init.deploy_storage import validate_deployment

        validate_deployment().apply()

    def read(self, key):
        return GlobalMetaConfig.get(key, config_level="namespace", instance_key="default", default=None)

    @override_settings(BKAPP_ENABLE_ITSM_V4=True)
    def test_itsm_v4_does_not_require_deployment_package_declaration(self):
        os.environ.pop("BKAPP_INIT_ITSM_APPROVAL_CONFIG", None)

        from services.web.entry.init.deploy_storage import validate_deployment

        deployment = validate_deployment()

        self.assertTrue(deployment.v4)
        self.assertFalse(ProcessApplication.objects.exists())

    def test_v4_preflight_does_not_require_redis_candidate(self):
        from services.web.entry.init.deploy_storage import validate_deployment

        os.environ["BKAPP_INIT_REDIS_CONFIG"] = "[]"
        deployment = validate_deployment()

        self.assertEqual(deployment.redis, [])

    def test_first_install_still_requires_redis_for_unregistered_snapshot(self):
        from services.web.entry.init.deploy_storage import validate_deployment

        os.environ["BKAPP_INIT_REDIS_CONFIG"] = "[]"
        with self.assertRaisesRegex(BKBaseResourceMappingError, "unique Redis fallback candidate"):
            validate_deployment().check_first_install()

    def test_complete_storage_input_adds_no_remote_probes(self):
        self.apply()
        self.assertEqual(self.read("default_cluster_id"), 11)
        self.assertEqual(self.read("default_queue_storage_cluster"), "queue")
        self.assertEqual(self.read("default_hdfs_storage_cluster"), "hdfs")
        self.assertEqual(self.read("default_replica_write_cluster_id"), {"bkbase_cluster_id": "doris"})
        self.assertEqual(
            self.read("bkbase_v4_flow_config"),
            {"operation_config": {}, "doris_databases": {"doris": "audit_events"}},
        )
        self.assertEqual(self.read("bkbase_v4_storage_clusters")["es"]["es"]["name"], "es")
        self.assertTrue(Namespace.objects.filter(namespace="default").exists())

    def test_storage_import_reports_writes_only_after_commit_and_reuse_on_redeploy(self):
        with self.captureOnCommitCallbacks() as callbacks:
            with self.assertLogs("app", level="INFO") as precommit:
                self.apply()
        self.assertNotIn("本地配置已写入", "\n".join(precommit.output))
        self.assertTrue(callbacks)
        with self.assertLogs("app", level="INFO") as commit:
            for callback in callbacks:
                callback()
        log = "\n".join(commit.output)
        self.assertIn("本地配置已写入", log)
        self.assertIn("default_queue_storage_cluster", log)
        self.assertIn("space=default", log)
        self.assertNotIn("audit_events", log)

        with self.assertLogs("app", level="INFO") as redeploy, self.captureOnCommitCallbacks(execute=True):
            self.apply()
        self.assertIn("本地配置沿用已有值", "\n".join(redeploy.output))
        self.assertNotIn("本地配置已写入", "\n".join(redeploy.output))

    def test_missing_fresh_event_database_rolls_back_local_declaration_import(self):
        config = json.loads(os.environ["BKAPP_INIT_BKBASE_V4_CONFIG"])
        config["default"]["flow_config"].pop("doris_databases")
        os.environ["BKAPP_INIT_BKBASE_V4_CONFIG"] = json.dumps(config)
        before = list(GlobalMetaConfig.objects.values_list("pk", "config_value"))
        with self.assertLogs("app", level="INFO") as captured, self.captureOnCommitCallbacks(execute=True):
            with self.assertRaisesRegex(BKBaseResourceMappingError, r"flow_config\.doris_databases\.doris"):
                self.apply()
        self.assertNotIn("本地配置已写入", "\n".join(captured.output))
        self.assertEqual(list(GlobalMetaConfig.objects.values_list("pk", "config_value")), before)

    def test_missing_doris_database_names_path_in_saved_flow_profile(self):
        config = json.loads(os.environ["BKAPP_INIT_BKBASE_V4_CONFIG"])
        config["default"]["flow_config"].pop("doris_databases")
        os.environ["BKAPP_INIT_BKBASE_V4_CONFIG"] = json.dumps(config)
        GlobalMetaConfig.set(
            "bkbase_v4_flow_config", {"operation_config": {}}, config_level="namespace", instance_key="default"
        )
        with self.assertRaises(BKBaseResourceMappingError) as caught:
            self.apply()
        message = str(caught.exception)
        self.assertIn("bkbase_v4_flow_config: space=default, field=doris_databases.doris", message)
        self.assertNotIn("field=flow_config.", message)
        self.assertEqual(self.read("bkbase_v4_flow_config"), {"operation_config": {}})

    def test_apply_ignores_undeclared_existing_namespaces_and_merges_doris_databases(self):
        Namespace.objects.create(namespace="legacy_unused", name="legacy_unused")
        GlobalMetaConfig.set(
            "bkbase_v4_flow_config",
            {"operation_config": {}, "doris_databases": {"other-doris": "other_db"}},
            config_level="namespace",
            instance_key="default",
        )
        self.apply()
        self.assertEqual(
            self.read("bkbase_v4_flow_config"),
            {"operation_config": {}, "doris_databases": {"other-doris": "other_db", "doris": "audit_events"}},
        )
        # 已有不同非空值仍拒绝静默换绑
        GlobalMetaConfig.set(
            "bkbase_v4_flow_config",
            {"operation_config": {}, "doris_databases": {"doris": "different_db"}},
            config_level="namespace",
            instance_key="default",
        )
        with self.assertRaises(BKBaseResourceMappingError):
            self.apply()
        self.assertEqual(self.read("bkbase_v4_flow_config")["doris_databases"]["doris"], "different_db")

    def test_same_storage_refs_reused_and_conflicts_rollback(self):
        self.apply()
        original = deepcopy(self.read("bkbase_v4_storage_clusters"))
        self.apply()
        self.assertEqual(self.read("bkbase_v4_storage_clusters"), original)
        GlobalMetaConfig.objects.filter(config_key="default_queue_storage_cluster").delete()
        changed = deepcopy(original)
        changed["doris"]["doris"]["name"] = "other"
        GlobalMetaConfig.set("bkbase_v4_storage_clusters", changed, config_level="namespace", instance_key="default")
        with self.assertRaises(BKBaseResourceMappingError):
            self.apply()
        self.assertIsNone(self.read("default_queue_storage_cluster"))
        self.assertEqual(self.read("bkbase_v4_storage_clusters"), changed)

    def test_redeploy_reuses_refs_already_registered(self):
        self.apply()
        previous = deepcopy(self.read("bkbase_v4_storage_clusters"))
        config = json.loads(os.environ["BKAPP_INIT_BKBASE_V4_CONFIG"])
        del config["default"]["storage_refs"]
        os.environ["BKAPP_INIT_BKBASE_V4_CONFIG"] = json.dumps(config)
        self.apply()
        self.assertEqual(self.read("bkbase_v4_storage_clusters"), previous)

    def test_redeploy_without_flow_profile_preserves_registered_configuration(self):
        self.apply()
        GlobalMetaConfig.set(
            "doris_event_physical_table_name", "legacy_event_table", config_level="namespace", instance_key="default"
        )
        legacy = {"operation_config": {"stream_sql_deploy_config": {"cluster": "StreamCluster/audit/legacy"}}}
        GlobalMetaConfig.set("bkbase_v4_flow_config", legacy, config_level="namespace", instance_key="default")
        os.environ.pop("BKAPP_INIT_BKBASE_V4_CONFIG")
        self.apply()
        self.assertEqual(self.read("bkbase_v4_flow_config"), legacy)

    def test_asset_hdfs_reuses_strategy_ref_when_same_id(self):
        self.apply()
        self.assertEqual(
            self.read("bkbase_v4_storage_clusters")["hdfs"],
            {"hdfs": {"kind": "Hdfs", "tenant": "tenant_a", "namespace": "clusters", "name": "hdfs"}},
        )

    def test_missing_ref_fails_and_empty_existing_defaults_can_be_filled_without_rebind(self):
        mapping = json.loads(os.environ["BKAPP_INIT_BKBASE_V4_CONFIG"])
        mapping["default"]["storage_refs"].pop("es")
        os.environ["BKAPP_INIT_BKBASE_V4_CONFIG"] = json.dumps(mapping)
        with self.assertRaises(BKBaseResourceMappingError):
            self.apply()
        self.assertIsNone(self.read("default_queue_storage_cluster"))
        os.environ.update(deployment_env())
        GlobalMetaConfig.set("default_hdfs_storage_cluster", "", config_level="namespace", instance_key="default")
        self.apply()
        self.assertEqual(self.read("default_hdfs_storage_cluster"), "hdfs")
        # 非空旧默认集群仍不静默换绑
        GlobalMetaConfig.set(
            "default_hdfs_storage_cluster", "other_hdfs", config_level="namespace", instance_key="default"
        )
        with self.assertRaises(BKBaseResourceMappingError):
            self.apply()
        self.assertEqual(self.read("default_hdfs_storage_cluster"), "other_hdfs")
