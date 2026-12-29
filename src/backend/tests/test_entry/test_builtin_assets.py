"""内置资产本地身份与共享回调路由的兼容回归。"""

from unittest import mock

from django.test import override_settings

from apps.exceptions import ParamsNotValid
from apps.meta.constants import ConfigLevelChoices
from apps.meta.models import GlobalMetaConfig, ResourceType, System
from apps.meta.resources import ResourceTypeSchema
from apps.permission.handlers.resource_types import ResourceEnum
from services.web.databus.collector.resources import ToggleJoinDataResource
from services.web.databus.collector.snapshot.join.http_pull import HttpPullHandler
from services.web.databus.constants import (
    ASSET_RISK_BKBASE_RT_ID_KEY,
    JoinDataType,
    SnapshotRunningStatus,
)
from services.web.databus.models import Snapshot
from services.web.databus.tasks import sync_asset_bkbase_rt_ids
from services.web.entry.constants import INIT_ASSET_FINISHED_KEY
from services.web.entry.init.base import SystemInitHandler
from tests.base import TestCase

ASSET_IDS = ("risk", "strategy", "strategy_tag", "ticket_permission", "ticket_node", "manual_event")
V4_SYSTEM_ID = "iam_v4_bk-audit"
CALLBACK_BASE = "https://shared.example.test"
CALLBACK_PATH = "/api/v1/iam/resources/"
CALLBACK_URL = CALLBACK_BASE + CALLBACK_PATH
INSTANCE_TENANT_HEADER = {"X-Bk-Tenant-Id": "runtime-tenant"}


@override_settings(BKAPP_INIT_SYSTEM="True")
class BuiltinAssetInitTests(TestCase):
    """本地资产 ID 与 IAM 后端、存量资源绑定相互独立。"""

    def _metadata(self, system_id=V4_SYSTEM_ID, resource_ids=ASSET_IDS):
        """准备已同步的本地元数据，不触发 IAM 同步。"""
        system = System.objects.create(
            system_id=system_id,
            instance_id="bk-audit",
            source_type="iam_v4",
            namespace=self.namespace,
            callback_url="https://audit.example.test/api/v1/iam/resources/",
            auth_token="synthetic-asset-token",
        )
        for resource_id in resource_ids:
            ResourceType.objects.create(
                system_id=system_id,
                resource_type_id=resource_id,
                name=resource_id,
                unique_id=f"{system_id}:{resource_id}",
            )
        return system

    @override_settings(BUILTIN_ASSET_SYSTEM_ID="")
    def test_backend_switch_without_asset_id_keeps_legacy_identity_and_markers(self):
        """仅切 IAM 后端不会补建另一套资产或丢失旧状态键。"""
        for backend in ("v3", "v4"):
            with self.subTest(backend=backend), override_settings(IAM_PERMISSION_BACKEND=backend):
                GlobalMetaConfig.set(INIT_ASSET_FINISHED_KEY, {"bk-audit-risk": True})
                with mock.patch("services.web.entry.init.base.resource.databus.collector.toggle_join_data") as toggle:
                    SystemInitHandler().init_asset()
                self.assertEqual({call.args[0]["system_id"] for call in toggle.call_args_list}, {"bk-audit"})
                self.assertEqual(
                    {call.args[0]["resource_type_id"] for call in toggle.call_args_list}, set(ASSET_IDS) - {"risk"}
                )
                self.assertTrue(GlobalMetaConfig.get(INIT_ASSET_FINISHED_KEY)["bk-audit-risk"])

    @override_settings(BUILTIN_ASSET_SYSTEM_ID=V4_SYSTEM_ID, IAM_PERMISSION_BACKEND="v4")
    def test_explicit_v4_fresh_install_uses_local_identity_without_changing_iam_resources(self):
        self._metadata()
        with mock.patch("services.web.entry.init.base.resource.databus.collector.toggle_join_data") as toggle:
            SystemInitHandler().init_asset()
        self.assertEqual(toggle.call_count, 6)
        self.assertEqual({call.args[0]["system_id"] for call in toggle.call_args_list}, {V4_SYSTEM_ID})
        self.assertEqual({call.args[0]["resource_type_id"] for call in toggle.call_args_list}, set(ASSET_IDS))
        self.assertEqual(
            GlobalMetaConfig.get(INIT_ASSET_FINISHED_KEY),
            {f"{V4_SYSTEM_ID}-{asset_id}": True for asset_id in ASSET_IDS},
        )
        self.assertEqual(ResourceEnum.MANUAL_EVENT.create_simple_instance("1").system, "bk-audit")

    @override_settings(BUILTIN_ASSET_SYSTEM_ID=V4_SYSTEM_ID)
    def test_each_registered_legacy_asset_blocks_new_identity_even_without_ready_rt(self):
        """六类旧登记任一存在即阻止另建，不以状态或 DataId/RT 是否存在筛选。"""
        self._metadata()
        for asset_id in ASSET_IDS:
            with self.subTest(asset_id=asset_id):
                snapshot = Snapshot.objects.create(
                    system_id="bk-audit", resource_type_id=asset_id, status=SnapshotRunningStatus.CLOSED
                )
                old_status = {f"bk-audit-{asset_id}": False, "historical-marker": True}
                GlobalMetaConfig.set(INIT_ASSET_FINISHED_KEY, old_status)
                with mock.patch("services.web.entry.init.base.resource.databus.collector.toggle_join_data") as toggle:
                    with self.assertRaisesRegex(ParamsNotValid, "bk-audit.*" + asset_id):
                        SystemInitHandler().init_asset()
                toggle.assert_not_called()
                snapshot.refresh_from_db()
                self.assertEqual(
                    (snapshot.system_id, snapshot.bkbase_data_id, snapshot.bkbase_table_id), ("bk-audit", None, None)
                )
                self.assertEqual(GlobalMetaConfig.get(INIT_ASSET_FINISHED_KEY), old_status)
                snapshot.delete()

    @override_settings(BUILTIN_ASSET_SYSTEM_ID=V4_SYSTEM_ID)
    def test_missing_local_system_fails_before_any_asset_write_or_marker_change(self):
        old_status = {"bk-audit-risk": True}
        GlobalMetaConfig.set(INIT_ASSET_FINISHED_KEY, old_status)
        with mock.patch("services.web.entry.init.base.resource.databus.collector.toggle_join_data") as toggle:
            with self.assertRaisesRegex(ParamsNotValid, V4_SYSTEM_ID):
                SystemInitHandler().init_asset()
        toggle.assert_not_called()
        self.assertEqual(GlobalMetaConfig.get(INIT_ASSET_FINISHED_KEY), old_status)

    @override_settings(BUILTIN_ASSET_SYSTEM_ID=V4_SYSTEM_ID)
    def test_missing_resource_metadata_lists_gaps_before_any_asset_write(self):
        self._metadata(resource_ids=("risk", "strategy"))
        GlobalMetaConfig.set(INIT_ASSET_FINISHED_KEY, {"bk-audit-risk": True})
        with mock.patch("services.web.entry.init.base.resource.databus.collector.toggle_join_data") as toggle:
            with self.assertRaises(ParamsNotValid) as caught:
                SystemInitHandler().init_asset()
        for asset_id in ("strategy_tag", "ticket_permission", "ticket_node", "manual_event"):
            self.assertIn(asset_id, str(caught.exception))
        toggle.assert_not_called()
        self.assertEqual(GlobalMetaConfig.get(INIT_ASSET_FINISHED_KEY), {"bk-audit-risk": True})

    @override_settings(BUILTIN_ASSET_SYSTEM_ID=V4_SYSTEM_ID)
    def test_explicit_id_ignores_third_party_and_non_asset_legacy_snapshots(self):
        self._metadata()
        Snapshot.objects.create(system_id="external", resource_type_id="risk")
        Snapshot.objects.create(system_id="bk-audit", resource_type_id="host")
        Snapshot.objects.create(system_id="bk-audit", resource_type_id="strategy", join_data_type=JoinDataType.BASIC)
        with mock.patch("services.web.entry.init.base.resource.databus.collector.toggle_join_data") as toggle:
            SystemInitHandler().init_asset()
        self.assertEqual({call.args[0]["system_id"] for call in toggle.call_args_list}, {V4_SYSTEM_ID})

    @override_settings(BUILTIN_ASSET_SYSTEM_ID=V4_SYSTEM_ID)
    def test_rt_sync_reads_new_identity_but_never_replaces_existing_rt(self):
        Snapshot.objects.create(
            system_id=V4_SYSTEM_ID,
            resource_type_id="risk",
            bkbase_data_id=123,
            bkbase_table_id="new_asset_risk_rt",
            status=SnapshotRunningStatus.RUNNING,
        )
        sync_asset_bkbase_rt_ids()
        self.assertEqual(
            GlobalMetaConfig.get(
                ASSET_RISK_BKBASE_RT_ID_KEY,
                config_level=ConfigLevelChoices.NAMESPACE,
                instance_key=self.namespace,
                default="",
            ),
            "new_asset_risk_rt",
        )
        GlobalMetaConfig.set(
            ASSET_RISK_BKBASE_RT_ID_KEY,
            "historical_risk_rt",
            config_level=ConfigLevelChoices.NAMESPACE,
            instance_key=self.namespace,
        )
        sync_asset_bkbase_rt_ids()
        self.assertEqual(
            GlobalMetaConfig.get(
                ASSET_RISK_BKBASE_RT_ID_KEY, config_level=ConfigLevelChoices.NAMESPACE, instance_key=self.namespace
            ),
            "historical_risk_rt",
        )

    @override_settings(BUILTIN_ASSET_SYSTEM_ID=V4_SYSTEM_ID)
    def test_default_strategy_reads_manual_event_from_new_identity(self):
        Snapshot.objects.create(
            system_id=V4_SYSTEM_ID,
            resource_type_id="manual_event",
            bkbase_table_id="new_manual_event_rt",
            status=SnapshotRunningStatus.RUNNING,
        )
        with mock.patch.object(SystemInitHandler, "_build_system_rule_audit_params", return_value={}) as build:
            SystemInitHandler().init_system_rule_audit()
        build.assert_called_once_with("new_manual_event_rt")


@override_settings(
    BUILTIN_ASSET_SYSTEM_ID=V4_SYSTEM_ID,
    BK_IAM_SYSTEM_ID="bk-audit",
    BK_IAM_RESOURCE_API_HOST=CALLBACK_BASE,
    BKPAAS_MULTI_TENANT_MODE=True,
    BK_TENANT_ID="runtime-tenant",
    SYSTEM_TENANT_ID="registration-tenant",
)
class BuiltinAssetCallbackTests(TestCase):
    """三路回调只向审计自有入口传实例租户，不使用 IAM 注册租户。"""

    def _metadata(self, system_id=V4_SYSTEM_ID, resource_id="manual_event"):
        system, _ = System.objects.get_or_create(
            system_id=system_id,
            defaults={
                "instance_id": system_id,
                "source_type": "iam_v4",
                "namespace": self.namespace,
                "callback_url": CALLBACK_URL,
                "auth_token": "synthetic-callback-token",
            },
        )
        resource_type = ResourceType.objects.create(
            system_id=system_id,
            resource_type_id=resource_id,
            name=resource_id,
            unique_id=f"{system_id}:{resource_id}",
        )
        return system, resource_type

    def _assert_three_routes(
        self, system, resource_type, expected_headers, *, expected_url=CALLBACK_URL, join_data_type=JoinDataType.ASSET
    ):
        """观察真实预检/Schema/PULL 产物，只隔离外部 HTTP 和缓存。"""
        response = mock.Mock(status_code=200)
        response.json.return_value = {"result": True, "data": {"properties": {"id": {"type": "string"}}}}
        with mock.patch("services.web.databus.collector.resources.requests.session") as session:
            post = session.return_value.post
            post.return_value = response
            ToggleJoinDataResource().pre_check(system.system_id, resource_type.resource_type_id, join_data_type)
            precheck_request = post.call_args
        schema_resource = ResourceTypeSchema()
        with mock.patch.object(schema_resource, "get_cache", return_value=None), mock.patch.object(
            schema_resource, "set_cache"
        ), mock.patch("apps.meta.resources.requests.session") as session:
            post = session.return_value.post
            post.return_value = response
            self.assertEqual(schema_resource.get_schema(system, resource_type)[0]["id"], "id")
            schema_request = post.call_args
        handler = HttpPullHandler(system, resource_type, Snapshot(), join_data_type)
        scope = handler.config["access_conf_info"]["resource"]["scope"][0]
        self.assertEqual((precheck_request.args[0], schema_request.kwargs["url"], scope["url"]), (expected_url,) * 3)
        authorization = {"Authorization": system.base64_token}
        self.assertEqual(
            {
                "precheck": precheck_request.kwargs["headers"],
                "schema": schema_request.kwargs["headers"],
                "pull": scope["headers"],
            },
            {
                "precheck": {**authorization, "X-Bk-Audit-Resource-Precheck": "1", **expected_headers},
                "schema": {**authorization, **expected_headers},
                "pull": {"Content-type": "application/json", **authorization, **expected_headers},
            },
        )
        self.assertIs(schema_request.kwargs["allow_redirects"], False)
        if expected_headers:
            self.assertIs(precheck_request.kwargs["allow_redirects"], False)
        else:
            self.assertNotIn("allow_redirects", precheck_request.kwargs)

    def test_builtin_asset_three_routes_use_runtime_tenant(self):
        for asset_id in ASSET_IDS:
            with self.subTest(asset_id=asset_id):
                self._assert_three_routes(*self._metadata(resource_id=asset_id), INSTANCE_TENANT_HEADER)

    def test_own_v3_system_receives_header_even_when_initialization_selects_v4_id(self):
        self._assert_three_routes(*self._metadata("bk-audit", "risk"), INSTANCE_TENANT_HEADER)

    @override_settings(BUILTIN_ASSET_SYSTEM_ID="")
    def test_own_v4_system_receives_header_even_when_initialization_retains_legacy_id(self):
        self._assert_three_routes(*self._metadata(), INSTANCE_TENANT_HEADER)

    @override_settings(BUILTIN_ASSET_SYSTEM_ID="deployment-local-audit")
    def test_explicitly_configured_own_system_receives_header(self):
        self._assert_three_routes(*self._metadata("deployment-local-audit"), INSTANCE_TENANT_HEADER)

    def test_third_party_system_does_not_receive_tenant_header(self):
        metadata = self._metadata("iam_v4_external", "risk")
        self._assert_three_routes(*metadata, {})
        self._assert_three_routes(*metadata, {}, join_data_type=JoinDataType.BASIC)

    def test_other_resource_on_own_callback_receives_tenant_header(self):
        self._assert_three_routes(*self._metadata(resource_id="system"), INSTANCE_TENANT_HEADER)

    @override_settings(BKPAAS_MULTI_TENANT_MODE=False)
    def test_single_tenant_callbacks_keep_original_headers(self):
        self._assert_three_routes(*self._metadata(), {})

    def test_basic_on_own_callback_receives_tenant_header(self):
        self._assert_three_routes(*self._metadata(), INSTANCE_TENANT_HEADER, join_data_type=JoinDataType.BASIC)

    @override_settings(BK_IAM_RESOURCE_API_HOST="https://shared.example.test:8443/deployment/")
    def test_own_endpoint_matches_final_url_with_deployment_prefix_and_resource_path(self):
        system, resource_type = self._metadata()
        system.callback_url = "https://shared.example.test:8443/deployment/"
        system.save(update_fields=["callback_url"])
        resource_type.path = CALLBACK_PATH
        resource_type.save(update_fields=["path"])
        self._assert_three_routes(
            system,
            resource_type,
            INSTANCE_TENANT_HEADER,
            expected_url="https://shared.example.test:8443/deployment/api/v1/iam/resources/",
        )

    def test_own_system_does_not_send_tenant_header_to_other_endpoints(self):
        system, resource_type = self._metadata()
        for base, path in (
            ("https://shared.example.test.other.example.test", CALLBACK_PATH),
            ("http://shared.example.test", CALLBACK_PATH),
            ("https://shared.example.test:8443", CALLBACK_PATH),
            (CALLBACK_BASE, "/api/v1/iam/resources"),
            (CALLBACK_BASE, "/api/v1/iam/resources/preview/"),
            (CALLBACK_BASE, "/api/v1/iam/resources/?mode=preview"),
        ):
            with self.subTest(base=base, path=path):
                system.callback_url = base
                system.save(update_fields=["callback_url"])
                resource_type.path = path
                resource_type.save(update_fields=["path"])
                self._assert_three_routes(system, resource_type, {}, expected_url=base + path)

    @override_settings(BK_IAM_RESOURCE_API_HOST=None, IAM_V4_CALLBACK_URL="https://shared.example.test/custom/")
    def test_custom_callback_trusts_only_configured_endpoint(self):
        system, resource_type = self._metadata()
        self._assert_three_routes(system, resource_type, {})
        system.callback_url = "https://shared.example.test/custom/"
        system.save(update_fields=["callback_url"])
        self._assert_three_routes(system, resource_type, INSTANCE_TENANT_HEADER, expected_url=system.callback_url)

    @override_settings(BK_IAM_RESOURCE_API_HOST=None, BK_BACKEND_URL=CALLBACK_BASE)
    def test_unconfigured_callback_base_does_not_imply_trust(self):
        self._assert_three_routes(*self._metadata(), {})
