"""API Push 跨项目来源查找的回归测试。"""

from copy import deepcopy
from unittest import mock

from bk_resource.exceptions import APIRequestError
from django.test import TestCase, override_settings

from services.web.bkbase import source
from services.web.bkbase.exceptions import BKBaseResourceMappingError
from services.web.databus.constants import CustomTypeEnum, SourcePlatformChoices
from services.web.databus.models import CollectorConfig


@override_settings(BKBASE_V4_DATA_SOURCE_NAMESPACE="audit_ingest", BKBASE_V4_API_PUSH_SOURCE_PROJECTS=())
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
        self.native = {
            "kind": "DataId",
            "metadata": {key: self.data_ref[key] for key in ("tenant", "namespace", "name")},
            "spec": {"predefined": {"dataId": 631}},
            "status": {"phase": "Ok"},
        }
        self.rows = {"bklog": [self.remote]}
        self.sdk = source.api.bk_base_v4
        self.projects = self.patch_api("namespaces_list", side_effect=AssertionError("Unexpected project discovery"))
        self.list_sources = self.patch_api("data_source_list", side_effect=self.list_project_sources)
        self.get_data = self.patch_api("data_id_get", return_value=self.native)

    def ref(self, kind, namespace, name):
        return {"kind": kind, "tenant": self.context["tenant"], "namespace": namespace, "name": name}

    def assert_searched(self, *projects):
        self.assertCountEqual([call.kwargs["namespace"] for call in self.list_sources.call_args_list], projects)
        self.projects.assert_not_called()

    def patch_api(self, name, **kwargs):
        patcher = mock.patch.object(self.sdk, name, **kwargs)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def list_project_sources(self, *, tenant, namespace, label_selector):
        self.assertEqual(tenant, self.context["tenant"])
        self.assertEqual(label_selector, "raw_data_id=631")
        return self.rows.get(namespace, [])

    def assert_unbound(self):
        self.collector.refresh_from_db()
        self.assertEqual(self.collector.bkbase_v4_resources, {})

    def test_unique_external_api_push_source_is_verified_and_persisted(self):
        binding = source.resolve_synced_source(self.context, self.collector)

        self.assert_searched("audit", "audit_ingest", "bklog")
        self.get_data.assert_called_once_with(namespace="shared_raw", name="data_opaque")
        self.collector.refresh_from_db()
        self.assertEqual(
            binding,
            {"data_source": self.source_ref, "data_id": self.data_ref, "source_raw_data_id": 631},
        )
        self.assertEqual(self.collector.bkbase_v4_resources, binding)

    @override_settings(BKBASE_V4_API_PUSH_SOURCE_PROJECTS=("shared_sync", "shared_sync"))
    def test_explicit_projects_replace_defaults_and_are_deduplicated(self):
        self.remote["metadata"]["namespace"] = "shared_sync"
        self.rows = {"shared_sync": [self.remote]}

        binding = source.resolve_synced_source(self.context, self.collector)

        self.assertEqual(binding["data_source"]["namespace"], "shared_sync")
        self.assertEqual(binding["data_id"], self.data_ref)
        self.assert_searched("shared_sync")

    @override_settings(BKBASE_V4_API_PUSH_SOURCE_PROJECTS=("shared_sync",))
    def test_explicit_project_miss_does_not_search_defaults_or_catalog(self):
        with self.assertRaisesMessage(BKBaseResourceMappingError, "Synced DataSource not found"):
            source.resolve_synced_source(self.context, self.collector)

        self.assert_searched("shared_sync")
        self.get_data.assert_not_called()
        self.assert_unbound()

    def test_other_collector_types_keep_configured_project_scope(self):
        self.collector.custom_type = CustomTypeEnum.LOG
        with self.assertRaises(BKBaseResourceMappingError):
            source.resolve_synced_source(self.context, self.collector)
        self.assert_searched("audit", "audit_ingest")
        self.get_data.assert_not_called()
        self.assert_unbound()

    def test_non_matching_source_is_rejected_without_native_scan(self):
        self.remote["metadata"]["labels"]["raw_data_id"] = "632"

        with self.assertRaisesMessage(BKBaseResourceMappingError, "Synced DataSource not found"):
            source.resolve_synced_source(self.context, self.collector)

        self.get_data.assert_not_called()
        self.assert_unbound()

    def test_duplicate_external_candidates_fail_without_persisting(self):
        another = deepcopy(self.remote)
        another["metadata"]["namespace"] = "audit_ingest"
        self.rows["audit_ingest"] = [another]

        with self.assertRaisesMessage(BKBaseResourceMappingError, "Ambiguous synced DataSource"):
            source.resolve_synced_source(self.context, self.collector)

        self.get_data.assert_not_called()
        self.assert_unbound()

    def test_incomplete_project_scan_cannot_confirm_a_candidate(self):
        def list_with_error(**kwargs):
            if kwargs["namespace"] == "audit_ingest":
                raise APIRequestError(module_name="bkbase_v4", url="/datasources/", result={})
            return self.list_project_sources(**kwargs)

        self.list_sources.side_effect = list_with_error
        with self.assertRaises(APIRequestError):
            source.resolve_synced_source(self.context, self.collector)
        self.get_data.assert_not_called()
        self.assert_unbound()

    def test_mismatched_or_pending_native_data_id_is_not_bound(self):
        for raw_id, phase, message in (
            (632, "Ok", "matching spec.predefined.dataId"),
            (631, "Pending", "Synced DataId is not ready"),
        ):
            with self.subTest(raw_id=raw_id, phase=phase):
                self.native["spec"]["predefined"]["dataId"] = raw_id
                self.native["status"]["phase"] = phase
                with self.assertRaisesMessage(BKBaseResourceMappingError, message):
                    source.resolve_synced_source(self.context, self.collector)
                self.assert_unbound()
