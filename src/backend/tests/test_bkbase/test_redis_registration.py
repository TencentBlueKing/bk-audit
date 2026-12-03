"""Redis注册经真实Handler/Resource.request保存权威Ref并供已有入库消费者使用。

只替换HTTP边界，注册与配置绑定不等于Redis连接、任务运行或数据验收。
"""
import json
from copy import deepcopy
from io import StringIO
from unittest import mock

import requests
from bk_resource.exceptions import APIRequestError
from blueapps.utils.logger import logger
from django.core.management.base import CommandError
from django.db import connection
from django.test import SimpleTestCase, override_settings

from api.bk_base_v4.default import InitDeadlineBeforeSend, StorageAssetCreate
from apps.meta.models import ResourceType, System
from services.web.bkbase import storage
from services.web.bkbase.common import get_bkbase_context
from services.web.bkbase.exceptions import (
    BKBaseResourceMappingError,
    RedisRegistrationPending,
)
from services.web.databus.collector.snapshot.join.base import BaseJoinDataHandler
from services.web.databus.collector.snapshot.join.etl_storage import (
    AssetEtlStorageHandler,
    JoinDataEtlStorageHandler,
)
from services.web.databus.models import RedisConfig, Snapshot, SnapshotStorage
from services.web.databus.storage.handler.redis import RedisHandler
from services.web.databus.storage.resources import CreateOrUpdateRedisResource
from services.web.databus.storage.serializers import RedisConnectionInfoSerializer
from services.web.entry.init.base import SystemInitHandler
from services.web.entry.init.deploy_diagnostics import deploy_command
from services.web.entry.init.v4_wait import V4InitWait
from tests.base import FastTransactionTestCase


@override_settings(
    BKBASE_V4_TENANT="tenant_a",
    BKBASE_V4_NAMESPACE="bk_project",
    BK_RESOURCE={"PLATFORM_AUTH_ENABLED": True, "PLATFORM_AUTH_ACCESS_USERNAME": "synthetic_platform"},
)
class RedisRegistrationParamsTests(SimpleTestCase):
    def setUp(self):
        self.info = {
            "enable_sentinel": False,
            "name_sentinel": "string",
            "host_sentinel": "string",
            "port_sentinel": 0,
            "host": "redis.synthetic.test",
            "port": 6379,
            "password": "synthetic_password",
        }

    def registration(self, info):
        return storage._redis_registration_params(
            {"resource_set_id": "synthetic_redis", "resource_set_name": "Synthetic Redis", "connection_info": info}
        )[2]

    @override_settings(
        BKPAAS_MULTI_TENANT_MODE=True,
        BK_TENANT_ID="tenant_a",
        BKBASE_API_VERSION="v4",
        BK_RESOURCE={"PLATFORM_AUTH_ENABLED": True, "PLATFORM_AUTH_ACCESS_USERNAME": ""},
    )
    def test_multitenant_redis_registration_does_not_require_legacy_platform_username(self):
        with mock.patch("api.bk_base_v4.tenant.get_admin_username", return_value="tenant_admin"):
            _, actor, payload = storage._redis_registration_params(
                {
                    "resource_set_id": "synthetic_redis",
                    "resource_set_name": "Synthetic Redis",
                    "connection_info": self.info,
                }
            )
        self.assertEqual(actor, "tenant_admin")
        self.assertEqual(payload["tenant"], "tenant_a")

    @override_settings(BKBASE_API_VERSION="v3")
    def test_v3_redis_registration_uses_configured_region(self):
        data = {
            "redis_name_en": "synthetic_redis",
            "redis_name": "Synthetic Redis",
            "connection_info": self.info,
            "version": "6.0",
        }
        handler = RedisHandler()
        handler.redis_config = mock.Mock()
        for region in ("inland", "SEA"):
            with (
                self.subTest(region=region),
                override_settings(BKBASE_GEOG_AREA_CODE=region),
                mock.patch.object(storage, "update_resource_set") as register,
                mock.patch(
                    "services.web.databus.storage.handler.redis.get_request_username",
                    return_value="synthetic_operator",
                ),
            ):
                handler.update_or_create(data)
                self.assertEqual(register.call_args.kwargs["geog_area_code"], region)

    def test_disabled_sentinel_placeholders_are_omitted_from_direct_connection(self):
        serializer = RedisConnectionInfoSerializer(data=self.info)
        self.assertTrue(serializer.is_valid(), serializer.errors)
        payload = self.registration(serializer.validated_data)
        self.assertEqual(
            payload["connection"],
            {
                "kind": "Redis",
                "config": {"host": "redis.synthetic.test", "port": 6379, "password": "synthetic_password"},
            },
        )

    def test_serializer_defaults_missing_sentinel_flag_to_direct_connection(self):
        info = {key: value for key, value in self.info.items() if key != "enable_sentinel"}
        serializer = RedisConnectionInfoSerializer(data=info)
        self.assertTrue(serializer.is_valid(), serializer.errors)
        payload = self.registration(serializer.validated_data)
        self.assertEqual(
            payload["connection"],
            {
                "kind": "Redis",
                "config": {"host": "redis.synthetic.test", "port": 6379, "password": "synthetic_password"},
            },
        )

    def test_sentinel_without_explicit_disable_and_invalid_direct_options_are_rejected(self):
        cases = [
            {**self.info, "enable_sentinel": True},
            {key: value for key, value in self.info.items() if key != "enable_sentinel"},
            {**self.info, "host": ""},
            {**self.info, "port": 0},
            {**self.info, "password": "*******"},
            {**self.info, "unsupported": "value"},
        ]
        for info in cases:
            with self.subTest(info=info), self.assertRaises(BKBaseResourceMappingError):
                self.registration(info)


@override_settings(
    BKBASE_API_VERSION="v4",
    BKBASE_V4_TENANT="tenant_a",
    BKBASE_V4_NAMESPACE="bk_project",
    APP_CODE="synthetic_app",
    SECRET_KEY="synthetic_secret",
    BK_RESOURCE={
        "PLATFORM_AUTH_ENABLED": True,
        "PLATFORM_AUTH_ACCESS_USERNAME": "synthetic_platform",
        "PLATFORM_AUTH_ACCESS_TOKEN": "synthetic_token",
    },
)
class RedisRegistrationTests(FastTransactionTestCase):
    def setUp(self):
        self.data = {
            "namespace": "audit_namespace",
            "redis_name_en": "synthetic_redis",
            "redis_name": "合成Redis",
            "connection_info": {
                "enable_sentinel": False,
                "host": "redis.synthetic.test",
                "port": 6379,
                "password": "synthetic_password",
            },
            "version": "6.0",
        }
        self.ref = {"kind": "Redis", "tenant": "tenant_a", "namespace": "bk_project", "name": "synthetic_redis"}
        self.calls = []
        self.asset = None
        self.post_error = None
        self.detail_error = False
        self.detail_ref = self.ref
        self.redirect_post = False
        self.post_response = None
        self.detail_response = None
        self.after_detail = None
        self.enterContext(mock.patch("requests.sessions.Session.request", side_effect=self.transport))
        self.enterContext(
            mock.patch(
                "services.web.databus.storage.handler.redis.get_request_username", return_value="synthetic_operator"
            )
        )

    def response(self, url, value, success=True, code="00", *, error_message="synthetic error"):
        response = requests.Response()
        response.status_code = 200
        response.url = url
        response._content = json.dumps(
            {"result": success, "code": code, "data": value, "message": None if success else error_message}
        ).encode()
        return response

    def transport(self, method, url, **kwargs):
        self.assertFalse(connection.in_atomic_block, "Redis network must not hold a DB transaction")
        self.calls.append((method.upper(), url, deepcopy(kwargs)))
        auth = json.loads(kwargs["headers"]["x-bkapi-authorization"])
        self.assertEqual(auth["bk_username"], "synthetic_platform")
        if "/res_manage/" in url:
            self.assertEqual(kwargs["headers"]["X-Bk-Tenant-Id"], "tenant_a")
            self.assertNotIn("tenant", kwargs.get("json", {}))
            self.assertNotIn("tenant", kwargs.get("params", {}))
        if method == "POST" and url.endswith("/res_manage/assets/storage/"):
            intent = RedisConfig.objects.get(redis_name_en=self.data["redis_name_en"])
            self.assertEqual(intent.extra["bkbase_v4"]["registration_state"], "registering")
            if self.post_response is not None:
                return self.post_response
            if self.asset is not None:
                return self.response(url, None, False, "1553003")
            self.asset = {
                "asset_name": self.data["redis_name_en"],
                "sub_type": "Redis",
                "belong_type": "project_private",
                "project_name": "bk_project",
                "resource_ns": deepcopy(self.detail_ref),
                "ext_properties": {"connection": {"config": {"password": "*******"}}},
            }
            if self.post_error:
                raise self.post_error
            response = self.response(url, {"asset_name": self.data["redis_name_en"]})
            if self.redirect_post:
                response.status_code = 307
            return response
        if method == "GET" and "/res_manage/assets/bk_project/Redis/" in url:
            if self.detail_error:
                raise requests.Timeout("synthetic detail timeout")
            if self.after_detail is not None:
                self.after_detail()
            if self.detail_response is not None:
                return self.detail_response
            if self.asset is None:
                return self.response(url, None, False, "1553002")
            value = deepcopy(self.asset)
            value["resource_ns"] = deepcopy(self.detail_ref)
            return self.response(url, value)
        if method == "GET" and url.endswith("/res_manage/assets/"):
            return self.response(
                url,
                {
                    "list": [] if self.asset is None else [deepcopy(self.asset)],
                    "total": int(self.asset is not None),
                    "pages_num": int(self.asset is not None),
                },
            )
        if method == "GET" and "/datastorages/" in url:
            return self.response(url, "Resource not found.", False, "1558025")
        if method == "POST" and url.endswith("/datastorages/"):
            return self.response(
                url,
                {
                    "kind": "DataStorage",
                    "metadata": kwargs["json"]["metadata"],
                    "spec": kwargs["json"]["spec"],
                    "status": {"phase": "Pending"},
                },
            )
        raise AssertionError("Unexpected endpoint: " + method + " " + url)

    def create(self):
        return RedisHandler().update_or_create(deepcopy(self.data))

    def posts(self):
        return [c for c in self.calls if c[0] == "POST" and "/res_manage/assets/storage/" in c[1]]

    def test_deployment_redis_reports_route_rejection_and_keeps_original_recovery(self):
        asset_name = "route_rejected_redis"
        self.data["redis_name_en"] = asset_name
        self.ref["name"] = asset_name
        self.post_response = self.response(
            "https://gateway.test/register",
            "SYNTH-RAW-RESPONSE",
            False,
            1640401,
            error_message="redis://user:SYNTH-CONNECTION@redis.example.test",
        )
        self.post_response.status_code = 404
        self.post_response.request = requests.Request("POST", self.post_response.url).prepare()
        stdout = StringIO()
        with self.assertLogs("app", level="INFO") as captured:
            with self.assertRaises(CommandError) as rejected, deploy_command(stdout, "deploy_init", "测试"):
                self.create()
            row = RedisConfig.objects.get(redis_name_en=self.data["redis_name_en"])
            self.assertEqual(row.extra["bkbase_v4"]["registration_state"], "unknown")
            self.assertEqual([call[0] for call in self.calls], ["POST"])
            self.post_response = None
            with deploy_command(stdout, "deploy_init", "测试"):
                self.assertEqual(self.create().pk, row.pk)
        self.assertEqual([call[0] for call in self.calls], ["POST", "GET", "POST", "GET"])
        diagnostic = "\n".join(log for log in captured.output if "[InitRedis]" in log) + stdout.getvalue()
        for evidence in (f"Redis 配置 ID={row.pk}", f"资产={asset_name}", "网关拒绝", "HTTP 404", "错误码 1640401"):
            self.assertIn(evidence, diagnostic)
        self.assertIn("同一部署配置", diagnostic)
        self.assertIn("确认原资产不存在", diagnostic)
        self.assertNotIn("repeat the same create request", str(rejected.exception))
        for secret in ("SYNTH-RAW-RESPONSE", "SYNTH-CONNECTION", "synthetic_password", "redis.synthetic.test"):
            self.assertNotIn(secret, diagnostic)

    def test_deployment_redis_reports_no_receipt_and_retries_when_native_absent(self):
        with self.assertLogs("app", level="INFO") as captured, deploy_command(StringIO(), "deploy_init", "测试"):
            row = self.unknown_registration()
        diagnostic = "\n".join(log for log in captured.output if "[InitRedis]" in log)
        self.assertIn("提交结果未知", diagnostic)
        self.assertIn("未记录上游响应", diagnostic)
        self.assertNotIn("网关拒绝", diagnostic)
        row.extra["bkbase_v4"].pop("error_http_status", None)
        row.extra["bkbase_v4"].pop("error_code", None)
        row.save(update_fields=["extra"])
        self.asset = None
        # 原资产原生不存在（1553002）时允许按原资产名重新提交并完成绑定
        with self.assertLogs("app", level="INFO") as captured, deploy_command(StringIO(), "deploy_init", "测试"):
            self.create()
        diagnostic = "\n".join(log for log in captured.output if "[InitRedis]" in log)
        self.assertIn("已确认原资产不存在", diagnostic)
        self.assertIn("正式 Ref 已保存", diagnostic)
        self.assertNotIn("HTTP 200", diagnostic)
        self.assertNotIn("网关拒绝", diagnostic)
        self.assertNotIn("同一部署配置", diagnostic)
        self.assertEqual([call[0] for call in self.calls], ["POST", "GET", "POST", "GET"])

    def test_deployment_redis_reports_accepted_while_waiting_for_ref_and_only_reads_on_resume(self):
        self.detail_response = self.response("https://synthetic.test", None, False, "1553002")
        with self.assertLogs("app", level="INFO") as captured, deploy_command(StringIO(), "deploy_init", "测试"):
            with self.assertRaises(RedisRegistrationPending) as pending:
                self.create()
            row = RedisConfig.objects.get(redis_name_en=self.data["redis_name_en"])
            self.assertEqual(row.extra["bkbase_v4"]["registration_state"], "accepted")
            self.assertNotIn("resource_ref", row.extra["bkbase_v4"])
            self.assertEqual([call[0] for call in self.calls], ["POST", "GET"])
            self.detail_response = None
            self.assertEqual(self.create().extra["bkbase_v4"]["resource_ref"], self.ref)
        self.assertEqual([call[0] for call in self.calls], ["POST", "GET", "GET"])
        diagnostic = "\n".join(log for log in captured.output if "[InitRedis]" in log)
        self.assertIn("已受理", diagnostic)
        self.assertIn("等待正式 Ref", diagnostic)
        self.assertIn("只回读", diagnostic)
        self.assertIn("错误码 1553002", diagnostic)
        self.assertNotIn("HTTP 200", diagnostic)
        self.assertIn("正式 Ref 已保存", diagnostic)
        self.assertNotIn("repeat the same create request", str(pending.exception))

    def test_deployment_redis_lookup_failure_does_not_overstate_previous_send_uncertainty(self):
        row = self.unknown_registration(route_rejected=True)
        self.detail_response = self.response("https://synthetic.test/detail", None, False, "1553002")
        self.detail_response.status_code = 403
        self.detail_response.request = requests.Request("GET", self.detail_response.url).prepare()
        stdout = StringIO()
        with (
            self.assertLogs("app", level="INFO") as captured,
            self.assertRaises(CommandError) as failed,
            deploy_command(stdout, "deploy_init", "测试"),
        ):
            self.create()
        row.refresh_from_db()
        self.assertEqual(row.extra["bkbase_v4"]["error_http_status"], 404)
        self.assertEqual(row.extra["bkbase_v4"]["error_code"], "1640401")
        self.assertEqual([call[0] for call in self.calls], ["POST", "GET"])
        diagnostic = "\n".join(log for log in captured.output if "[InitRedis]" in log) + stdout.getvalue()
        self.assertIn("原资产未能核实", diagnostic)
        self.assertIn("HTTP 403", diagnostic)
        self.assertIn("本次不会重发", diagnostic)
        self.assertNotIn("提交结果未知", diagnostic)
        self.assertNotIn("is unknown", str(failed.exception))

    def test_deployment_redis_omits_untrusted_upstream_error_code_and_body(self):
        self.post_response = self.response(
            "https://gateway.test/register",
            "SYNTH-RAW-RESPONSE",
            False,
            "SYNTH-UNTRUSTED-CODE",
            error_message="redis://user:SYNTH-CONNECTION@redis.example.test",
        )
        self.post_response.status_code = 503
        self.post_response.request = requests.Request("POST", self.post_response.url).prepare()
        stdout = StringIO()
        with (
            self.assertLogs("app", level="INFO") as captured,
            self.assertRaises(CommandError),
            deploy_command(stdout, "deploy_init", "测试"),
        ):
            self.create()
        diagnostic = "\n".join(log for log in captured.output if "[InitRedis]" in log) + stdout.getvalue()
        self.assertIn("HTTP 503", diagnostic)
        self.assertIn("提交结果未知", diagnostic)
        for secret in ("SYNTH-RAW-RESPONSE", "SYNTH-CONNECTION", "SYNTH-UNTRUSTED-CODE"):
            self.assertNotIn(secret, diagnostic)

    def test_v4_init_redis_accepted_lookup_waits_without_second_post(self):
        self.detail_response = self.response("https://synthetic.test", None, False, "1553002")
        handler = SystemInitHandler()
        with mock.patch("services.web.entry.init.base.get_secret_json", return_value=[self.data]), mock.patch.object(
            handler, "_init_redis", side_effect=lambda _: self.create()
        ), mock.patch.object(handler, "post_init"), mock.patch(
            "services.web.entry.init.v4_wait.sleep", side_effect=lambda _: setattr(self, "detail_response", None)
        ):
            handler.init_redis(v4_wait=V4InitWait(300))
        row = RedisConfig.objects.get(redis_name_en=self.data["redis_name_en"])
        self.assertEqual(row.extra["bkbase_v4"]["resource_ref"], self.ref)
        self.assertEqual(len(self.posts()), 1)

    def test_v4_init_redis_lookup_permission_error_fails_immediately(self):
        self.detail_response = self.response("https://synthetic.test", None, False, "1553002")
        self.detail_response.status_code = 403
        self.detail_response.request = requests.Request("GET", self.detail_response.url).prepare()
        handler = SystemInitHandler()
        with mock.patch("services.web.entry.init.base.get_secret_json", return_value=[self.data]), mock.patch.object(
            handler, "_init_redis", side_effect=lambda _: self.create()
        ), mock.patch.object(handler, "post_init") as post_init, mock.patch(
            "services.web.entry.init.v4_wait.sleep"
        ) as wait, self.assertRaises(
            BKBaseResourceMappingError
        ):
            handler.init_redis(v4_wait=V4InitWait(300))
        post_init.assert_not_called()
        wait.assert_not_called()
        self.assertEqual(len(self.posts()), 1)

    def test_v4_init_redis_can_recover_write_that_never_reached_transport(self):
        with mock.patch.object(
            StorageAssetCreate, "before_request", side_effect=InitDeadlineBeforeSend("synthetic before send")
        ), self.assertRaises(APIRequestError):
            self.create()
        row = RedisConfig.objects.get(redis_name_en=self.data["redis_name_en"])
        self.assertIs(row.extra["bkbase_v4"]["init_not_dispatched"], True)
        self.assertEqual(self.posts(), [])

        bound = self.create()
        self.assertEqual(bound.pk, row.pk)
        self.assertEqual(bound.extra["bkbase_v4"]["resource_ref"], self.ref)
        self.assertEqual(len(self.posts()), 1)

    def test_handler_registers_private_asset_with_platform_identity_and_persists_authoritative_ref(self):
        result = CreateOrUpdateRedisResource().request(deepcopy(self.data))
        row = RedisConfig.objects.get(redis_id=result["redis_id"])
        payload = self.posts()[0][2]["json"]
        self.assertEqual(payload["project_name"], "bk_project")
        self.assertEqual(payload["asset_name"], self.data["redis_name_en"])
        self.assertEqual(payload["asset_alias"], self.data["redis_name"])
        self.assertEqual(payload["belong_type"], "project_private")
        self.assertTrue(payload["sync_to_iam"])
        self.assertTrue(payload["encrypt_password"])
        self.assertEqual(
            payload["connection"],
            {
                "kind": "Redis",
                "config": {"host": "redis.synthetic.test", "port": 6379, "password": "synthetic_password"},
            },
        )
        for key in ("bk_username", "admin", "share", "bk_biz_id", "namespace", "version"):
            self.assertNotIn(key, payload)
        self.assertEqual(row.extra["bkbase_v4"]["resource_ref"], self.ref)
        self.assertEqual(row.extra["bkbase_v4"]["registration_state"], "bound")
        self.assertEqual(row.admin, ["synthetic_platform"])
        self.assertEqual(row.namespace, "audit_namespace")
        self.assertEqual(row.connection_info["password"], "synthetic_password")

    def test_registered_ref_is_used_by_real_redis_selection_and_storage_consumer(self):
        row = self.create()
        row.extra.update(count=3, systems=[], future={"preserve": True})
        row.save(update_fields=["extra"])
        system = System.objects.create(system_id="redis_system", namespace="audit_namespace")
        kind = ResourceType.objects.create(
            system_id=system.system_id, resource_type_id="asset", unique_id="redis_system:asset"
        )
        rt = {"kind": "ResultTable", "tenant": "tenant_a", "namespace": "tables", "name": "actual_rt"}
        owner = Snapshot.objects.create(
            system_id=system.system_id, resource_type_id="asset", bkbase_v4_resources={"result_table": rt}
        )
        handler = JoinDataEtlStorageHandler(11, system, kind, "redis", snapshot=owner)
        stored = SnapshotStorage.objects.create(snapshot=owner, storage_type="redis")
        upper = mock.Mock(snapshot=owner, system=system, resource_type=kind, storage_type="redis")
        upper.etl_storage_handler_cls.return_value = handler
        with mock.patch.object(storage.GlobalMetaConfig, "get", return_value={}), mock.patch.object(
            storage, "resource_lock"
        ):
            self.assertFalse(BaseJoinDataHandler.create_data_storage(upper))
        stored.refresh_from_db()
        self.assertEqual(stored.status, "preparing")
        payload = next(c[2]["json"] for c in self.calls if c[0] == "POST" and c[1].endswith("/datastorages/"))
        self.assertEqual(payload["spec"]["tableInfo"]["storage"], self.ref)
        row.refresh_from_db()
        self.assertEqual(row.extra["count"], 4)
        self.assertEqual(row.extra["systems"], [system.system_id])
        self.assertEqual(row.extra["future"], {"preserve": True})
        self.assertEqual(row.extra["bkbase_v4"]["resource_ref"], self.ref)

    def test_resource_preserves_password_and_rejects_unknown_or_db(self):
        for option in ("db", "unknown_option"):
            data = deepcopy(self.data)
            data["connection_info"][option] = 2
            with self.assertRaises(Exception):
                CreateOrUpdateRedisResource().request(data)
            self.assertFalse(self.posts())
        data = deepcopy(self.data)
        data["connection_info"]["password"] = "  synthetic password  "
        CreateOrUpdateRedisResource().request(data)
        self.assertEqual(self.posts()[0][2]["json"]["connection"]["config"]["password"], "  synthetic password  ")

    def test_registered_and_legacy_mapping_conflict_or_incomplete_rejected(self):
        row = self.create()
        context = get_bkbase_context()
        mapping = {"redis": {"synthetic_redis": {**self.ref, "name": "other"}}}
        with mock.patch.object(storage.GlobalMetaConfig, "get", return_value=mapping):
            with self.assertRaises(BKBaseResourceMappingError):
                storage.resolve_storage_cluster(
                    context,
                    audit_namespace="audit_namespace",
                    storage_type="redis",
                    legacy_cluster_id="synthetic_redis",
                )
            row.extra["bkbase_v4"]["registration_state"] = "unknown"
            row.save(update_fields=["extra"])
            with self.assertRaises(BKBaseResourceMappingError):
                storage.resolve_storage_cluster(
                    context,
                    audit_namespace="audit_namespace",
                    storage_type="redis",
                    legacy_cluster_id="synthetic_redis",
                )
            row.extra.pop("bkbase_v4")
            row.save(update_fields=["extra"])
            self.assertEqual(
                storage.resolve_storage_cluster(
                    context,
                    audit_namespace="audit_namespace",
                    storage_type="redis",
                    legacy_cluster_id="synthetic_redis",
                ),
                mapping["redis"]["synthetic_redis"],
            )

    def test_join_redis_storage_state_requires_running_observation(self):
        owner = Snapshot.objects.create(system_id="state_system", resource_type_id="asset")
        row = SnapshotStorage.objects.create(snapshot=owner, storage_type="redis")
        handler = mock.Mock(snapshot=owner, system=mock.Mock(), resource_type=mock.Mock(), storage_type="redis")
        operation = handler.etl_storage_handler_cls.return_value.create_storage
        for state, expected, ready in [(None, "preparing", False), ("running", "running", True)]:
            operation.return_value = {"task_state": state}
            self.assertEqual(BaseJoinDataHandler.create_data_storage(handler), ready)
            row.refresh_from_db()
            self.assertEqual(row.status, expected)
        operation.return_value = {"task_state": "failed"}
        with self.assertRaises(BKBaseResourceMappingError):
            BaseJoinDataHandler.create_data_storage(handler)
        row.refresh_from_db()
        self.assertEqual(row.status, "failed")
        operation.side_effect = RuntimeError("failure")
        with self.assertRaises(RuntimeError):
            BaseJoinDataHandler.create_data_storage(handler)
        row.refresh_from_db()
        self.assertEqual(row.status, "failed")

    def test_asset_redis_rejects_unimplemented_maintenance_before_storage_write(self):
        system = System.objects.create(system_id="asset_guard", namespace="audit_namespace")
        kind = ResourceType.objects.create(
            system_id=system.system_id, resource_type_id="asset", unique_id="asset_guard:asset"
        )
        owner = Snapshot.objects.create(system_id=system.system_id, resource_type_id="asset")
        handler = AssetEtlStorageHandler(11, system, kind, "redis", snapshot=owner)
        handler.__dict__["schema_fields"] = []
        with mock.patch.object(storage, "configure_storage") as write:
            for update in (False, True):
                with self.assertRaises(BKBaseResourceMappingError) as caught:
                    handler.create_storage(update=update)
                self.assertIn("maintenance", str(caught.exception))
            write.assert_not_called()
        with mock.patch.object(JoinDataEtlStorageHandler, "create_storage", return_value="ok"):
            handler.storage_type = "doris"
            self.assertEqual(handler.create_storage(), "ok")
            handler.storage_type = "redis"
            with override_settings(BKBASE_API_VERSION="v3"):
                self.assertEqual(handler.create_storage(), "ok")

    def test_accepted_registration_detail_retry_only_reads_without_reposting(self):
        self.detail_error = True
        with self.assertRaises(BKBaseResourceMappingError):
            self.create()
        row = RedisConfig.objects.get(redis_name_en=self.data["redis_name_en"])
        self.assertEqual(row.extra["bkbase_v4"]["registration_state"], "accepted")
        self.assertNotIn("resource_ref", row.extra["bkbase_v4"])
        row.extra.update(count=7, systems=["existing_system"])
        row.save(update_fields=["extra"])
        self.detail_error = False
        bound = self.create()
        self.assertEqual(bound.pk, row.pk)
        self.assertEqual(len(self.posts()), 1)
        self.assertEqual(bound.extra["count"], 7)
        self.assertEqual(bound.extra["systems"], ["existing_system"])
        self.assertEqual(bound.extra["bkbase_v4"]["resource_ref"], self.ref)

    def test_unknown_registration_does_not_retry_post_or_adopt_found_resource(self):
        self.post_error = requests.Timeout("synthetic creation outcome unknown")
        with self.assertRaises(BKBaseResourceMappingError):
            self.create()
        self.post_error = None
        with self.assertRaises(BKBaseResourceMappingError):
            self.create()
        self.assertEqual(len(self.posts()), 1)
        row = RedisConfig.objects.get(redis_name_en=self.data["redis_name_en"])
        self.assertEqual(row.extra["bkbase_v4"]["registration_state"], "unknown")
        self.assertNotIn("resource_ref", row.extra["bkbase_v4"])

    def unknown_registration(self, *, route_rejected=False):
        """经真实注册链制造不确定结果，仅替换供应商 HTTP 边界。"""
        if route_rejected:
            self.post_response = self.response("https://gateway.test/register", None, False, 1640401)
            self.post_response.status_code = 404
            self.post_response.request = requests.Request("POST", self.post_response.url).prepare()
        else:
            self.post_error = requests.Timeout("synthetic creation outcome unknown")
        with self.assertRaises(BKBaseResourceMappingError):
            self.create()
        self.post_response = None
        self.post_error = None
        return RedisConfig.objects.get(redis_name_en=self.data["redis_name_en"])

    def test_unknown_registration_recovers_matching_private_asset_without_reposting_or_mask_reuse(self):
        row = self.unknown_registration()
        self.asset["ext_properties"]["connection"] = {
            "kind": "Redis",
            "config": {"host": "redis.synthetic.test", "port": 6379, "password": "*******"},
        }
        row.extra.update(count=9, systems=["existing_system"], future={"preserve": True})
        row.save(update_fields=["extra"])
        recovered = self.create()
        self.assertEqual(recovered.pk, row.pk)
        self.assertEqual(recovered.extra["bkbase_v4"]["registration_state"], "bound")
        self.assertEqual(recovered.extra["bkbase_v4"]["resource_ref"], self.ref)
        self.assertEqual(recovered.connection_info["password"], "synthetic_password")
        self.assertEqual(recovered.extra["count"], 9)
        self.assertEqual(recovered.extra["systems"], ["existing_system"])
        self.assertEqual(recovered.extra["future"], {"preserve": True})
        self.assertEqual(len(self.posts()), 1)

    def test_unknown_route_rejected_registration_retries_only_after_authoritative_absence(self):
        row = self.unknown_registration(route_rejected=True)
        self.assertIsNone(self.asset)
        recovered = self.create()
        self.assertEqual(recovered.pk, row.pk)
        self.assertEqual(recovered.extra["bkbase_v4"]["registration_state"], "bound")
        self.assertEqual(len(self.posts()), 2)
        self.assertEqual([method for method, _, _ in self.calls], ["POST", "GET", "POST", "GET"])

    def test_unknown_timeout_and_registering_retry_post_when_native_absent(self):
        row = self.unknown_registration()
        self.asset = None
        row.extra["bkbase_v4"].pop("error_code", None)
        row.extra["bkbase_v4"].pop("write_not_forwarded", None)
        row.save(update_fields=["extra"])
        self.create()
        row.refresh_from_db()
        self.assertEqual(row.extra["bkbase_v4"]["registration_state"], "bound")
        self.assertEqual(len(self.posts()), 2)

        # REGISTERING 中断残留同样可通过原生 GET 核对后安全重发
        self.data["redis_name_en"] = "synthetic_redis_registering"
        self.ref["name"] = "synthetic_redis_registering"
        row2 = self.unknown_registration()
        row2.extra["bkbase_v4"]["registration_state"] = "registering"
        row2.save(update_fields=["extra"])
        self.asset = None
        self.create()
        row2.refresh_from_db()
        self.assertEqual(row2.extra["bkbase_v4"]["registration_state"], "bound")

    def test_route_retry_timeout_can_recover_when_native_absent(self):
        row = self.unknown_registration(route_rejected=True)
        self.post_error = requests.Timeout("synthetic retried creation outcome unknown")
        with self.assertRaises(BKBaseResourceMappingError):
            self.create()
        self.post_error = None
        self.asset = None
        self.create()
        row.refresh_from_db()
        self.assertEqual(row.extra["bkbase_v4"]["registration_state"], "bound")
        self.assertEqual(len(self.posts()), 3)

    def test_unknown_other_write_failures_retry_when_native_absent_and_allow_password_fix(self):
        for index, (status, code) in enumerate(
            ((500, 1640401), (503, "1553002"), (404, "1553002"), (200, 1640401), (404, ""))
        ):
            with self.subTest(status=status, code=code):
                name = f"synthetic_redis_{index}"
                self.data["redis_name_en"] = name
                self.ref["name"] = name
                self.post_response = self.response("https://gateway.test/register", None, False, code)
                self.post_response.status_code = status
                self.post_response.request = requests.Request("POST", self.post_response.url).prepare()
                before = len(self.posts())
                with self.assertRaises(BKBaseResourceMappingError):
                    self.create()
                self.post_response = None
                self.asset = None
                # 允许未 BOUND 状态下修正密码后续跑
                self.data["connection_info"]["password"] = "fixed_synthetic_password"
                self.create()
                self.assertEqual(len(self.posts()), before + 2)

    def test_unknown_registration_cannot_silently_migrate_to_another_project(self):
        self.unknown_registration()
        with override_settings(BKBASE_V4_NAMESPACE="another_project"):
            with self.assertRaises(BKBaseResourceMappingError):
                self.create()
        self.assertEqual(len(self.posts()), 1)

    def test_concurrent_in_flight_registering_waits_and_stale_failure_cannot_overwrite(self):
        row = self.unknown_registration()
        # 模拟进程 A 刚落 REGISTERING 且仍在途（租约未过期）
        row.extra["bkbase_v4"]["registration_state"] = "registering"
        row.extra["bkbase_v4"]["inflight_until"] = 9999999999
        row.save(update_fields=["extra"])
        self.asset = None
        before_posts = len(self.posts())
        with self.assertRaises(RedisRegistrationPending):
            self.create()
        self.assertEqual(len(self.posts()), before_posts)

        # 模拟进程 A 持旧快照迟到返回 1553003，此时库已被进程 B 推进到 BOUND，CAS 拒绝覆盖
        stale_config = RedisConfig.objects.get(pk=row.pk)
        row.extra["bkbase_v4"]["registration_state"] = "bound"
        row.extra["bkbase_v4"]["resource_ref"] = deepcopy(self.ref)
        row.extra["bkbase_v4"]["inflight_until"] = 0
        row.save(update_fields=["extra"])
        conflict = self.response("https://gateway.test/register", None, False, "1553003")
        conflict.status_code = 409
        conflict.request = requests.Request("POST", conflict.url).prepare()
        self.post_response = conflict
        stale_params = {
            "resource_set_id": self.data["redis_name_en"],
            "resource_set_name": self.data["redis_name"],
            "connection_info": deepcopy(self.data["connection_info"]),
            "tag": [],
        }
        with self.assertRaises(BKBaseResourceMappingError):
            storage._submit_redis_registration(stale_config, stale_params)
        row.refresh_from_db()
        self.assertEqual(row.extra["bkbase_v4"]["registration_state"], "bound")
        self.assertEqual(row.extra["bkbase_v4"]["resource_ref"], self.ref)

    def test_unknown_retry_loses_atomic_qualification_without_reposting(self):
        row = self.unknown_registration(route_rejected=True)

        def competitor_claims_registration():
            row.refresh_from_db()
            row.extra["bkbase_v4"]["registration_state"] = "registering"
            row.save(update_fields=["extra"])

        self.after_detail = competitor_claims_registration
        with self.assertRaises(BKBaseResourceMappingError):
            self.create()
        self.assertEqual(len(self.posts()), 1)
        self.assertEqual(self.calls[-1][0], "GET")

    def test_stale_absence_cannot_claim_after_competitor_returns_to_same_route_failure(self):
        row = self.unknown_registration(route_rejected=True)

        def competitor_retries_and_is_route_rejected_again():
            self.after_detail = None
            self.post_response = self.response("https://gateway.test/register", None, False, 1640401)
            self.post_response.status_code = 404
            self.post_response.request = requests.Request("POST", self.post_response.url).prepare()
            with self.assertRaises(BKBaseResourceMappingError):
                self.create()
            self.post_response = None

        self.after_detail = competitor_retries_and_is_route_rejected_again
        with self.assertRaises(BKBaseResourceMappingError):
            self.create()
        self.assertEqual(len(self.posts()), 2)
        row.refresh_from_db()
        self.assertEqual(row.extra["bkbase_v4"]["registration_state"], "unknown")
        recovered = self.create()
        self.assertEqual(recovered.extra["bkbase_v4"]["registration_state"], "bound")
        self.assertEqual(len(self.posts()), 3)

    def test_unknown_route_rejected_read_failures_and_non_authoritative_absence_never_repost(self):
        row = self.unknown_registration(route_rejected=True)
        for status, result, code, value in (
            (200, False, "1553001", None),
            (200, False, "1553005", None),
            (403, False, "1553002", None),
            (404, False, 1640401, None),
            (200, False, "1553002", {}),
            (200, True, "1553002", None),
        ):
            with self.subTest(status=status, result=result, code=code, value=value):
                response = self.response("https://gateway.test/detail", value, result, code)
                response.status_code = status
                response.request = requests.Request("GET", response.url).prepare()
                self.detail_response = response
                with self.assertRaises(BKBaseResourceMappingError):
                    self.create()
                row.refresh_from_db()
                self.assertEqual(row.extra["bkbase_v4"]["registration_state"], "unknown")
        self.assertEqual(len(self.posts()), 1)
        self.assertEqual(len([call for call in self.calls if call[0] == "GET"]), 6)

    def test_unknown_registration_detail_redirect_cannot_authorize_retry(self):
        self.unknown_registration(route_rejected=True)
        self.detail_response = self.response("https://gateway.test/detail", None, False, "1553002")
        self.detail_response.status_code = 302
        self.detail_response.headers["Location"] = "https://other.synthetic.test/detail"
        with self.assertRaises(BKBaseResourceMappingError):
            self.create()
        self.assertEqual(len(self.posts()), 1)
        self.assertEqual([method for method, _, _ in self.calls], ["POST", "GET"])
        self.assertIs(self.calls[-1][2].get("allow_redirects"), False)

    def test_unknown_matching_identity_with_conflicting_or_missing_connection_never_binds(self):
        row = self.unknown_registration()
        original = deepcopy(self.asset)
        cases = [
            {"asset_name": "other_redis"},
            {"project_name": "other_project"},
            {"belong_type": "shared"},
            {"sub_type": "MySQL"},
            {"ext_properties": None},
            {"ext_properties": {"connection": {"kind": "Redis", "config": {"password": "*******"}}}},
            {
                "ext_properties": {
                    "connection": {"kind": "MySQL", "config": {"host": "redis.synthetic.test", "port": 6379}}
                }
            },
            {
                "ext_properties": {
                    "connection": {"kind": "Redis", "config": {"host": "other.synthetic.test", "port": 6379}}
                }
            },
            {
                "ext_properties": {
                    "connection": {"kind": "Redis", "config": {"host": "redis.synthetic.test", "port": 6380}}
                }
            },
            {
                "ext_properties": {
                    "connection": {"kind": "Redis", "config": {"host": "redis.synthetic.test", "port": 6379, "db": 1}}
                }
            },
        ]
        for patch in cases:
            self.asset = {**deepcopy(original), **patch}
            with self.subTest(patch=patch), self.assertRaises(BKBaseResourceMappingError):
                self.create()
            row.refresh_from_db()
            self.assertEqual(row.extra["bkbase_v4"]["registration_state"], "unknown")
            self.assertNotIn("resource_ref", row.extra["bkbase_v4"])
        self.assertEqual(len(self.posts()), 1)
        self.assertEqual(len([call for call in self.calls if call[0] == "GET"]), len(cases))

    def test_unverified_or_wrong_tenant_ref_never_becomes_bound(self):
        self.detail_ref = {**self.ref, "tenant": "other_tenant"}
        with self.assertRaises(BKBaseResourceMappingError):
            self.create()
        row = RedisConfig.objects.get(redis_name_en=self.data["redis_name_en"])
        self.assertEqual(row.extra["bkbase_v4"]["registration_state"], "accepted")
        self.assertNotIn("resource_ref", row.extra["bkbase_v4"])

    def test_unknown_registration_requires_explicit_matching_resource_ref(self):
        row = self.unknown_registration()
        self.asset["ext_properties"]["connection"] = {
            "kind": "Redis",
            "config": {"host": "redis.synthetic.test", "port": 6379},
        }
        for ref in (
            {key: value for key, value in self.ref.items() if key != "tenant"},
            {**self.ref, "tenant": "other_tenant"},
            {**self.ref, "name": "other_redis"},
        ):
            with self.subTest(ref=ref):
                self.detail_ref = ref
                with self.assertRaises(BKBaseResourceMappingError):
                    self.create()
                row.refresh_from_db()
                self.assertEqual(row.extra["bkbase_v4"]["registration_state"], "unknown")
                self.assertNotIn("resource_ref", row.extra["bkbase_v4"])
        self.assertEqual(len(self.posts()), 1)
        # 同租户其他项目 Ref 可正常绑定
        self.detail_ref = {**self.ref, "namespace": "other_project"}
        self.create()
        row.refresh_from_db()
        self.assertEqual(row.extra["bkbase_v4"]["registration_state"], "bound")
        self.assertEqual(row.extra["bkbase_v4"]["resource_ref"]["namespace"], "other_project")

    def test_sentinel_and_masked_password_are_rejected_before_registering(self):
        for params in ({"enable_sentinel": True}, {"password": "*******"}):
            with self.subTest(params=params):
                self.data["connection_info"].update(params)
                with self.assertRaises(BKBaseResourceMappingError):
                    self.create()
                self.assertFalse(RedisConfig.objects.exists())
                self.assertEqual(self.calls, [])
                self.data["connection_info"] = {
                    "enable_sentinel": False,
                    "host": "redis.synthetic.test",
                    "port": 6379,
                    "password": "synthetic_password",
                }

    def test_existing_update_is_skipped_and_resource_returns_the_registered_configuration(self):
        row = self.create()
        old = RedisConfig.objects.filter(pk=row.pk).values().get()
        before = len(self.calls)
        changed = {
            **self.data,
            "redis_id": row.pk,
            "redis_name": "Changed Redis",
            "version": "7.0",
            "connection_info": {
                **self.data["connection_info"],
                "host": "redis.changed.synthetic.test",
                "password": "synthetic_changed_secret",
            },
        }
        with self.assertLogs(logger, level="WARNING") as emitted:
            result = CreateOrUpdateRedisResource().request(changed)
        expected = {
            key: old[key]
            for key in [
                "redis_id",
                "namespace",
                "redis_name_en",
                "redis_name",
                "admin",
                "connection_info",
                "version",
                "extra",
                "is_deleted",
            ]
        }
        # BKSEC 1578945：响应白名单剔除连接密码，其余字段仍与库内原记录一致
        expected["connection_info"] = {key: value for key, value in old["connection_info"].items() if key != "password"}
        self.assertEqual(result, expected)
        row.refresh_from_db()
        self.assertEqual(RedisConfig.objects.filter(pk=row.pk).values().get(), old)
        self.assertEqual(row.extra["bkbase_v4"]["registration_state"], "bound")
        self.assertEqual(len(self.calls), before)
        logs = "\n".join(emitted.output)
        self.assertIn("跳过", logs)
        self.assertNotIn("synthetic_changed_secret", logs)
        self.assertNotIn("redis.changed.synthetic.test", logs)

    def test_existing_unverified_update_does_not_manufacture_a_bound_registration(self):
        row = RedisConfig.objects.create(
            namespace=self.data["namespace"],
            redis_name_en=self.data["redis_name_en"],
            redis_name=self.data["redis_name"],
            connection_info=self.data["connection_info"],
            version=self.data["version"],
            admin=["synthetic_operator"],
            extra={"bkbase_v4": {"registration_state": "unknown", "payload_digest": "synthetic_original_digest"}},
        )
        old = RedisConfig.objects.filter(pk=row.pk).values().get()
        with self.assertLogs(logger, level="WARNING"):
            result = RedisHandler(row.pk).update_or_create({**self.data, "redis_name": "Changed Redis"})
        self.assertIsInstance(result, RedisConfig)
        self.assertEqual(result.pk, row.pk)
        self.assertEqual(result.extra, old["extra"])
        self.assertEqual(result.connection_info, old["connection_info"])
        self.assertEqual(RedisConfig.objects.filter(pk=row.pk).values().get(), old)
        self.assertEqual(self.calls, [])

    def test_same_tenant_duplicate_asset_is_not_adopted_or_reposted(self):
        self.asset = {"asset_name": self.data["redis_name_en"], "belong_type": "shared"}
        for _ in range(2):
            with self.assertRaises(BKBaseResourceMappingError):
                self.create()
        self.assertEqual(len(self.posts()), 1)
        row = RedisConfig.objects.get(redis_name_en=self.data["redis_name_en"])
        self.assertEqual(row.extra["bkbase_v4"]["registration_state"], "rejected")
        self.assertNotIn("resource_ref", row.extra["bkbase_v4"])

    def test_registration_redirect_is_unknown_without_automatic_post_follow(self):
        self.redirect_post = True
        with self.assertRaises(BKBaseResourceMappingError):
            self.create()
        self.assertIs(self.posts()[0][2]["allow_redirects"], False)
        row = RedisConfig.objects.get(redis_name_en=self.data["redis_name_en"])
        self.assertEqual(row.extra["bkbase_v4"]["registration_state"], "unknown")

    def test_registered_list_and_shared_detail_preserve_authoritative_owner_namespace(self):
        self.asset = {"asset_name": "shared_redis", "belong_type": "shared", "project_name": "owner_project"}
        self.detail_ref = {**self.ref, "namespace": "owner_project", "name": "shared_redis"}
        page = storage.list_registered_redis_assets(page=2, page_size=10, asset_name="redis")
        self.assertEqual(page["list"][0]["project_name"], "owner_project")
        call = self.calls[-1][2]
        self.assertEqual(call["params"]["project_name"], "bk_project")
        self.assertEqual(call["params"]["sub_types"], ["Redis"])
        self.assertEqual((call["params"]["page"], call["params"]["page_size"]), (2, 10))
        detail = storage.api.bk_base_v4.storage_asset_get.request(
            tenant="tenant_a", project_name="bk_project", sub_type="Redis", asset_name="shared_redis"
        )
        self.assertEqual(detail["resource_ns"], self.detail_ref)
        self.assertNotIn("project_name", self.calls[-1][2]["params"])

    def test_repeat_bound_request_returns_same_row_without_post_or_mask_reuse(self):
        first = self.create()
        second = self.create()
        self.assertEqual(first.pk, second.pk)
        self.assertEqual(len(self.posts()), 1)
        self.assertEqual(second.connection_info["password"], "synthetic_password")

    def test_changed_create_payload_does_not_mutate_existing_bound_registration(self):
        row = self.create()
        before = deepcopy(row.extra)
        self.data["connection_info"]["port"] = 6380
        with self.assertRaises(BKBaseResourceMappingError):
            self.create()
        self.assertEqual(len(self.posts()), 1)
        row.refresh_from_db()
        self.assertEqual(row.extra, before)
        self.assertEqual(row.connection_info["port"], 6379)

    def test_unbound_registration_is_not_available_for_redis_selection(self):
        self.detail_error = True
        with self.assertRaises(BKBaseResourceMappingError):
            self.create()
        System.objects.create(system_id="redis_system", namespace="audit_namespace")
        with self.assertRaises(BKBaseResourceMappingError):
            RedisHandler.pick_redis("redis_system")

    @override_settings(BKBASE_V4_NAMESPACE="")
    def test_missing_trusted_project_never_uses_frontend_audit_namespace(self):
        with self.assertRaises(BKBaseResourceMappingError):
            self.create()
        self.assertEqual(self.calls, [])
        self.assertFalse(RedisConfig.objects.exists())

    @override_settings(
        BK_RESOURCE={"PLATFORM_AUTH_ENABLED": False, "PLATFORM_AUTH_ACCESS_USERNAME": "synthetic_platform"}
    )
    def test_disabled_platform_auth_does_not_claim_caller_as_platform_admin(self):
        with self.assertRaises(BKBaseResourceMappingError):
            self.create()
        self.assertEqual(self.calls, [])
        self.assertFalse(RedisConfig.objects.exists())

    @override_settings(BKBASE_API_VERSION="v3")
    def test_v3_handler_keeps_original_registration_and_admin(self):
        with mock.patch.object(storage.api.bk_base, "create_resource_set", return_value={}) as legacy:
            row = self.create()
        self.assertEqual(row.admin, ["synthetic_operator"])
        self.assertEqual(legacy.call_args.kwargs["resource_set_id"], self.data["redis_name_en"])
        self.assertFalse(legacy.call_args.kwargs["share"])
        self.assertEqual(legacy.call_args.kwargs["bk_username"], "synthetic_operator")
        self.assertEqual(self.calls, [])
