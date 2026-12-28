"""BKLog 采集项跨项目来源查找的回归测试。"""

from copy import deepcopy
from types import SimpleNamespace
from unittest import mock

from bk_resource.exceptions import APIRequestError
from django.core.exceptions import PermissionDenied
from django.test import TestCase, override_settings

from api.bk_base_v4.default import DataSourceList
from services.web.bkbase import source
from services.web.bkbase.exceptions import BKBaseResourceMappingError
from services.web.databus.collector import resources
from services.web.databus.constants import CustomTypeEnum, SourcePlatformChoices
from services.web.databus.models import CollectorConfig


@override_settings(
    BKBASE_V4_DATA_SOURCE_NAMESPACE="audit_ingest",
    BKBASE_V4_API_PUSH_SOURCE_PROJECTS=("audit", "audit_ingest", "bklog"),
)
class ApiPushSourceDiscoveryTests(TestCase):
    def setUp(self):
        self.context = {"version": "v4", "tenant": "tenant_a", "namespace": "audit"}
        self.collector = CollectorConfig.objects.create(
            system_id="app",
            bk_biz_id=42,
            bk_data_id=631,
            collector_plugin_id=1,
            collector_config_id=101,
            custom_type=CustomTypeEnum.OTLP_LOG,
            source_platform=SourcePlatformChoices.BKLOG,
        )
        self.source_ref = self.ref("DataSource", "bklog", "source_opaque")
        self.data_ref = self.ref("DataId", "shared_raw", "data_opaque")
        self.remote = {
            "kind": "DataSource",
            "metadata": {
                **{key: self.source_ref[key] for key in ("tenant", "namespace", "name")},
                "labels": {"raw_data_id": "631"},
            },
            "spec": {"data_id": self.data_ref},
        }
        self.rows = {"bklog": [self.remote]}
        self.projects = self.patch_api("namespaces_list", side_effect=AssertionError("Unexpected project discovery"))
        self.get_data = self.patch_api("data_id_get", side_effect=AssertionError("Unexpected DataId read"))
        patcher = mock.patch.object(
            DataSourceList, "perform_request", autospec=True, side_effect=self.list_project_sources
        )
        self.addCleanup(patcher.stop)
        self.list_sources = patcher.start()

    def ref(self, kind, namespace, name):
        return {"kind": kind, "tenant": self.context["tenant"], "namespace": namespace, "name": name}

    def assert_searched(self, *projects):
        self.assertCountEqual([call.args[1]["namespace"] for call in self.list_sources.call_args_list], projects)
        self.projects.assert_not_called()

    def patch_api(self, name, **kwargs):
        patcher = mock.patch.object(source.api.bk_base_v4, name, **kwargs)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def list_project_sources(self, _, params):
        self.assertEqual(params["tenant"], self.context["tenant"])
        self.assertEqual(params["label_selector"], "raw_data_id=631")
        return self.rows.get(params["namespace"], [])

    def assert_unbound(self):
        self.collector.refresh_from_db()
        self.assertEqual(self.collector.bkbase_v4_resources, {})

    def test_unique_external_api_push_source_is_found_via_bulk_request(self):
        with mock.patch.object(
            DataSourceList, "bulk_request", autospec=True, side_effect=DataSourceList.bulk_request
        ) as batch:
            binding = source.resolve_synced_source(self.context, self.collector)

        batch.assert_called_once()
        self.assert_searched("audit", "audit_ingest", "bklog")
        self.get_data.assert_not_called()
        self.collector.refresh_from_db()
        self.assertEqual(
            binding,
            {"data_source": self.source_ref, "data_id": self.data_ref, "source_raw_data_id": 631},
        )
        self.assertEqual(self.collector.bkbase_v4_resources, binding)

    @override_settings(BKBASE_V4_API_PUSH_SOURCE_PROJECTS=("audit", "audit_ingest", "bklog", "shared_sync"))
    def test_extra_configured_project_is_searched(self):
        self.remote["metadata"]["namespace"] = "shared_sync"
        self.rows = {"shared_sync": [self.remote]}

        binding = source.resolve_synced_source(self.context, self.collector)

        self.assertEqual(binding["data_source"]["namespace"], "shared_sync")
        self.assertEqual(binding["data_id"], self.data_ref)
        self.assert_searched("audit", "audit_ingest", "bklog", "shared_sync")

    @override_settings(BKBASE_V4_API_PUSH_SOURCE_PROJECTS=("shared_sync",))
    def test_explicit_project_miss_does_not_search_defaults_or_catalog(self):
        with self.assertRaisesMessage(BKBaseResourceMappingError, "Synced DataSource not found"):
            source.resolve_synced_source(self.context, self.collector)

        self.assert_searched("shared_sync")
        self.get_data.assert_not_called()
        self.assert_unbound()

    @override_settings(BKPAAS_MULTI_TENANT_MODE=True)
    def test_multi_tenant_log_binds_bklog_source(self):
        self.collector.custom_type = CustomTypeEnum.LOG
        source.resolve_synced_source(self.context, self.collector)
        self.assert_searched("audit", "audit_ingest", "bklog")
        self.collector.refresh_from_db()
        self.assertEqual(self.collector.bkbase_v4_resources["data_source"], self.source_ref)
        self.assertEqual(self.collector.bkbase_v4_resources["data_id"], self.data_ref)

    @override_settings(
        BKPAAS_MULTI_TENANT_MODE=True, BKBASE_API_VERSION="v4", BKBASE_V4_TENANT="tenant_a", BK_TENANT_ID="tenant_a"
    )
    def test_multi_tenant_log_tail_discovers_without_binding_and_prefers_saved_ref(self):
        self.collector.custom_type = CustomTypeEnum.LOG
        tail = self.patch_api("data_id_tail", return_value=["sample"])
        self.assertEqual(source.get_rawdata_tail(owner=self.collector, bk_data_id=631), [{"value": "sample"}])
        self.assert_searched("audit", "audit_ingest", "bklog")
        tail.assert_called_once_with(namespace="shared_raw", name="data_opaque")
        self.assert_unbound()

        self.list_sources.reset_mock()
        self.collector.bkbase_v4_resources = {"data_id": self.ref("DataId", "audit", "saved")}
        source.get_rawdata_tail(owner=self.collector, bk_data_id=631)
        self.list_sources.assert_not_called()
        tail.assert_called_with(namespace="audit", name="saved")

    @override_settings(
        BKPAAS_MULTI_TENANT_MODE=False,
        BKBASE_API_VERSION="v4",
        BKBASE_V4_TENANT="tenant_a",
        BKBASE_V4_NAMESPACE="audit",
    )
    def test_single_tenant_unbound_api_push_tail_keeps_original_scope(self):
        with self.assertRaisesMessage(BKBaseResourceMappingError, "Synced DataSource missing or ambiguous"):
            source.get_rawdata_tail(owner=self.collector, bk_data_id=631)
        self.assert_searched("audit", "audit_ingest")

    @override_settings(BKPAAS_MULTI_TENANT_MODE=True, BKBASE_V4_NAMESPACE="audit")
    def test_existing_bkbase_source_does_not_search_bklog(self):
        self.collector.source_platform = SourcePlatformChoices.BKBASE
        self.collector.custom_type = CustomTypeEnum.LOG
        with self.assertRaises(BKBaseResourceMappingError):
            source.resolve_synced_source(self.context, self.collector)
        self.assert_searched("audit", "audit_ingest")
        self.assert_unbound()

    @override_settings(BKPAAS_MULTI_TENANT_MODE=False, BKBASE_V4_NAMESPACE="audit")
    def test_single_tenant_log_clean_binds_bklog_source(self):
        self.collector.custom_type = CustomTypeEnum.LOG
        source.resolve_synced_source(self.context, self.collector, raw_data_id=631)
        self.assert_searched("audit", "audit_ingest", "bklog")
        self.collector.refresh_from_db()
        self.assertEqual(
            self.collector.bkbase_v4_resources,
            {"data_source": self.source_ref, "data_id": self.data_ref, "source_raw_data_id": 631},
        )

    @override_settings(
        BKPAAS_MULTI_TENANT_MODE=False,
        BKBASE_API_VERSION="v4",
        BKBASE_V4_TENANT="tenant_a",
        BKBASE_V4_NAMESPACE="audit",
    )
    def test_single_tenant_log_tail_discovers_bklog_source_without_binding(self):
        self.collector.custom_type = CustomTypeEnum.LOG
        self.collector.save(update_fields=["custom_type"])
        tail = self.patch_api("data_id_tail", return_value=["sample"])
        request = SimpleNamespace(user=SimpleNamespace(is_authenticated=True))
        with mock.patch.object(resources, "get_local_request", return_value=request), mock.patch.object(
            resources.SystemPermissionHandler, "generate_permission"
        ) as permission:
            permission.return_value.has_permission.return_value = False
            with self.assertRaises(PermissionDenied):
                resources.GetDataIdTail().request({"bk_data_id": 631})
            self.list_sources.assert_not_called()
            tail.assert_not_called()
            permission.return_value.has_permission.return_value = True
            result = resources.GetDataIdTail().request({"bk_data_id": 631})
        self.assertEqual(result, [{"value": "sample"}])
        self.assert_searched("audit", "audit_ingest", "bklog")
        tail.assert_called_once_with(namespace="shared_raw", name="data_opaque")
        self.assert_unbound()

    def test_non_matching_source_is_rejected_without_native_scan(self):
        self.remote["metadata"]["labels"]["raw_data_id"] = "632"

        with self.assertRaisesMessage(BKBaseResourceMappingError, "Synced DataSource not found"):
            source.resolve_synced_source(self.context, self.collector)

        self.get_data.assert_not_called()
        self.assert_unbound()

    def test_duplicate_candidates_pick_first_by_project_priority_and_reject_same_project_duplicates(self):
        # 跨项目命中同一 raw_data_id 时按项目列表顺序选第一个（不阻塞链路）
        another = deepcopy(self.remote)
        another["metadata"]["namespace"] = "audit_ingest"
        self.rows["audit_ingest"] = [another]

        with override_settings(BKBASE_V4_API_PUSH_SOURCE_PROJECTS=("audit_ingest", "audit", "bklog")):
            binding = source.resolve_synced_source(self.context, self.collector)
        self.assertEqual(binding["data_source"]["namespace"], "audit_ingest")

        # 同一项目内出现两条不同 DataSource 共享同一 raw_data_id 仍报错
        self.collector.bkbase_v4_resources = {}
        self.collector.save(update_fields=["bkbase_v4_resources"])
        dup = deepcopy(another)
        dup["metadata"]["name"] = "source_opaque_2"
        self.rows = {"audit_ingest": [another, dup]}
        with override_settings(BKBASE_V4_API_PUSH_SOURCE_PROJECTS=("audit_ingest", "audit", "bklog")):
            with self.assertRaisesMessage(BKBaseResourceMappingError, "Ambiguous synced DataSource"):
                source.resolve_synced_source(self.context, self.collector)
        self.assert_unbound()

    def test_partial_project_error_does_not_block_matched_project_and_raises_when_none_matched(self):
        # bklog 返回 403 不阻塞 audit_ingest 已找到的唯一匹配
        self.remote["metadata"]["namespace"] = "audit_ingest"
        self.rows = {"audit_ingest": [self.remote]}

        def list_with_403(resource, params):
            if params["namespace"] == "bklog":
                error = APIRequestError(module_name="bkbase_v4", url="/datasources/", result="forbidden")
                error.http_status = 403
                raise error
            return self.list_project_sources(resource, params)

        self.list_sources.side_effect = list_with_403
        binding = source.resolve_synced_source(self.context, self.collector)
        self.assertEqual(binding["data_source"]["namespace"], "audit_ingest")
        self.assertEqual(binding["data_id"], self.data_ref)

        # 若所有项目均未命中且存在查询失败，抛出首个查询异常区分“确实不存在”与“有项目查询失败”
        self.collector.bkbase_v4_resources = {}
        self.collector.save(update_fields=["bkbase_v4_resources"])
        self.rows = {}
        with self.assertRaises(APIRequestError):
            source.resolve_synced_source(self.context, self.collector)
        self.assert_unbound()

    def test_invalid_data_id_reference_is_not_bound(self):
        self.remote["spec"]["data_id"] = {**self.data_ref, "name": None}

        with self.assertRaises(BKBaseResourceMappingError):
            source.resolve_synced_source(self.context, self.collector)

        self.get_data.assert_not_called()
        self.assert_unbound()

    def test_missing_bklog_project_404_is_skipped_without_blocking_audit_project(self):
        self.remote["metadata"]["namespace"] = "audit_ingest"
        self.rows = {"audit_ingest": [self.remote]}

        def list_with_missing_bklog(resource, params):
            if params["namespace"] == "bklog":
                error = APIRequestError(module_name="bkbase_v4", url="/datasources/", result="project not found")
                error.http_status = 404
                raise error
            return self.list_project_sources(resource, params)

        self.list_sources.side_effect = list_with_missing_bklog
        binding = source.resolve_synced_source(self.context, self.collector)
        self.assertEqual(binding["data_source"]["namespace"], "audit_ingest")
        self.assertEqual(binding["data_id"], self.data_ref)
