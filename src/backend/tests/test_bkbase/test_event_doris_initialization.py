"""Doris V4 event storage initialization keeps stable physical targets."""

import json
from contextlib import contextmanager
from copy import deepcopy
from unittest import mock

import requests
from django.db import connection
from django.test import override_settings

from api.bk_base_v4.default import BkBaseV4Resource, InitDeadlineBeforeSend
from services.web.bkbase import clean, flow, storage
from services.web.bkbase.constants import (
    BKBASE_V4_FLOW_CONFIG,
    BKBASE_V4_STORAGE_CLUSTER_MAP,
    TaskState,
)
from services.web.bkbase.exceptions import BKBaseResourceMappingError
from services.web.databus.collector_plugin.handlers import EventCollectorEtlHandler
from services.web.databus.constants import (
    COLLECTOR_PLUGIN_ID,
    DEFAULT_REPLICA_WRITE_STORAGE_CONFIG_KEY,
    DEFAULT_STORAGE_CONFIG_KEY,
    DORIS_EVENT_BKBASE_RT_ID_KEY,
    DORIS_EVENT_PHYSICAL_TABLE_NAME_KEY,
    DORIS_EVENT_STORAGE_CONFIG_KEY,
    PluginSceneChoices,
)
from services.web.databus.models import CollectorPlugin
from tests.base import FastTransactionTestCase

_NO_DEFAULT = object()


@override_settings(
    BKBASE_API_VERSION="v4",
    BKBASE_V4_TENANT="tenant_a",
    BKBASE_V4_NAMESPACE="audit",
    BKBASE_V4_STREAM_CLUSTER="synthetic_stream",
    DEFAULT_BK_BIZ_ID=1,
)
class EventDorisInitializationTests(FastTransactionTestCase):
    def setUp(self):
        self.logical = "1_bklog.events"
        self.rt_ref = {"kind": "ResultTable", "tenant": "tenant_a", "namespace": "inputs", "name": "native_events"}
        self.cluster = {"kind": "Doris", "tenant": "tenant_a", "namespace": "clusters", "name": "doris_a"}
        self.plugin = CollectorPlugin.objects.create(
            namespace="audit",
            collector_plugin_id=7,
            collector_plugin_name="Synthetic events",
            collector_plugin_name_en="events",
            bkdata_biz_id=1,
            table_id=1,
            index_set_id=1,
            plugin_scene=PluginSceneChoices.EVENT,
            bkbase_v4_resources={"result_table": self.rt_ref, "result_table_id": self.logical},
        )
        self.configs = {
            COLLECTOR_PLUGIN_ID: 7,
            DEFAULT_STORAGE_CONFIG_KEY: 30,
            DEFAULT_REPLICA_WRITE_STORAGE_CONFIG_KEY: {"bkbase_cluster_id": "legacy_doris"},
            BKBASE_V4_STORAGE_CLUSTER_MAP: {"doris": {"legacy_doris": self.cluster}},
            BKBASE_V4_FLOW_CONFIG: {"doris_databases": {"doris_a": "audit_db"}},
        }
        self.storage_resource = None
        self.writes = []
        self.create_phase = "Pending"
        self.fail_next_post = False

        self.enterContext(mock.patch.object(flow.GlobalMetaConfig, "get", side_effect=self.get_config))
        self.enterContext(mock.patch.object(flow.GlobalMetaConfig, "set", side_effect=self.save_config))
        self.enterContext(mock.patch.object(clean, "configure_clean", return_value={"task_state": TaskState.RUNNING}))
        self.enterContext(mock.patch.object(clean, "_verified_result_table_ref", return_value=self.rt_ref))
        self.enterContext(mock.patch.object(storage, "resource_lock"))
        self.enterContext(mock.patch.object(BkBaseV4Resource, "build_header", return_value={}))
        self.enterContext(mock.patch.object(EventCollectorEtlHandler, "get_bk_data_id", return_value=11))
        self.enterContext(mock.patch("requests.sessions.Session.request", side_effect=self.transport))

    def get_config(self, key=None, *args, **kwargs):
        config_key = key or kwargs.get("config_key")
        default = kwargs.get("default", _NO_DEFAULT)
        if config_key in self.configs:
            return deepcopy(self.configs[config_key])
        if default is _NO_DEFAULT:
            raise RuntimeError(f"MetaConfig Not Exist: {config_key}")
        return deepcopy(default)

    def save_config(self, config_key, config_value, **kwargs):
        self.configs[config_key] = deepcopy(config_value)

    def transport(self, method, url, **kwargs):
        self.assertFalse(connection.in_atomic_block, "HTTP must not retain row-lock transaction")
        if method == "GET":
            self.assertIn("/datastorages/", url)
            value = self.storage_resource
            envelope = (
                {"result": False, "code": "1558025", "data": None}
                if value is None
                else {"result": True, "code": "00", "data": deepcopy(value)}
            )
        else:
            self.assertIn(method, ("POST", "PUT"))
            self.assertIn("/datastorages/", url)
            payload = deepcopy(kwargs["json"])
            self.writes.append((method, url, payload))
            if method == "POST" and self.fail_next_post:
                self.fail_next_post = False
                raise requests.Timeout("simulated DataStorage response timeout")
            self.storage_resource = {
                "kind": "DataStorage",
                **payload,
                "status": {"phase": self.create_phase},
            }
            envelope = {"result": True, "code": "00", "data": deepcopy(self.storage_resource)}

        response = requests.Response()
        response.status_code = 200
        response.url = url
        response.request = requests.Request(method, url).prepare()
        response._content = json.dumps(envelope).encode()
        return response

    def set_remote_storage(self, physical_table_name):
        ref = storage.storage_ref(
            storage.get_bkbase_context(),
            self.plugin,
            rt_ref=self.rt_ref,
            cluster_ref=self.cluster,
            purpose="main",
        )
        self.storage_resource = {
            "kind": "DataStorage",
            "metadata": {**ref, "annotations": {}},
            "spec": {
                "tableInfo": {
                    "source": deepcopy(self.rt_ref),
                    "storage": deepcopy(self.cluster),
                    "physical_table_name": physical_table_name,
                },
                "taskFieldSetting": {},
            },
            "status": {"phase": "Ok"},
        }

    def run_plugin_init(self, *, raise_errors=False):
        return EventCollectorEtlHandler(plugin=self.plugin).create_or_update(raise_errors=raise_errors)

    def test_empty_install_uses_configured_database_and_stable_table(self):
        self.run_plugin_init()

        self.assertEqual(self.writes[0][0], "POST")
        self.assertEqual(
            self.writes[0][2]["spec"]["tableInfo"]["physical_table_name"],
            "audit_db.mapleleaf_1_bklog_events",
        )
        self.plugin.refresh_from_db()
        self.assertFalse(self.plugin.has_storage)
        self.assertNotIn(DORIS_EVENT_STORAGE_CONFIG_KEY, self.configs)
        self.assertNotIn(DORIS_EVENT_BKBASE_RT_ID_KEY, self.configs)
        self.assertNotIn(DORIS_EVENT_PHYSICAL_TABLE_NAME_KEY, self.configs)

        self.storage_resource["status"]["phase"] = "Ok"
        self.run_plugin_init()

        self.plugin.refresh_from_db()
        self.assertTrue(self.plugin.has_storage)
        self.assertTrue(self.plugin.bkbase_v4_resources["ready"])
        self.assertEqual(self.configs[DORIS_EVENT_PHYSICAL_TABLE_NAME_KEY], "audit_db.mapleleaf_1_bklog_events")

    def test_missing_database_stops_before_create(self):
        self.configs[BKBASE_V4_FLOW_CONFIG] = {"doris_databases": {}}

        with self.assertRaises(BKBaseResourceMappingError) as raised:
            self.run_plugin_init(raise_errors=True)

        self.assertIn("doris_a", str(raised.exception))
        self.assertIn("database", str(raised.exception).lower())
        self.assertFalse(any(method == "POST" for method, _, _ in self.writes))

    def test_missing_registered_storage_is_not_recreated(self):
        self.plugin.has_storage = True
        self.plugin.save(update_fields=["has_storage"])
        self.configs[DORIS_EVENT_PHYSICAL_TABLE_NAME_KEY] = "old_db.events"

        self.run_plugin_init()

        self.assertFalse(any(method == "POST" for method, _, _ in self.writes))

    def test_unknown_first_storage_write_reissues_when_native_missing(self):
        self.fail_next_post = True

        self.run_plugin_init()
        self.run_plugin_init()

        # 第二次运行经原生 GET 确认 DataStorage 不存在后，允许按原 Ref 重发
        self.assertEqual(sum(method == "POST" for method, _, _ in self.writes), 2)
        self.plugin.refresh_from_db()
        self.assertEqual(
            self.plugin.bkbase_v4_resources["physical_targets"]["main"],
            "audit_db.mapleleaf_1_bklog_events",
        )

    def test_stale_owner_reissues_missing_intent_or_observes_existing(self):
        @contextmanager
        def claim_before_lock(context, ref):
            current = CollectorPlugin.objects.get(pk=self.plugin.pk)
            binding = deepcopy(current.bkbase_v4_resources)
            binding["event_storage_create_intent"] = {
                "ref": deepcopy(ref),
                "physical_table_name": "audit_db.mapleleaf_1_bklog_events",
            }
            CollectorPlugin.objects.filter(pk=current.pk).update(bkbase_v4_resources=binding)
            yield

        # 若 GET 仅返回网关 404（非原生不存在），保持只观察不重发
        from bk_resource.exceptions import APIRequestError

        gateway_404 = APIRequestError(module_name="bkbase_v4", url="/datastorages/", result="gateway 404")
        gateway_404.http_status = 404
        with mock.patch.object(storage, "resource_lock", side_effect=claim_before_lock), mock.patch.object(
            storage, "get_native_resource_or_none", side_effect=gateway_404
        ):
            self.run_plugin_init()

        self.assertFalse(any(method == "POST" for method, _, _ in self.writes))

    def test_deadline_before_send_clears_intent_for_safe_retry(self):
        with mock.patch.object(
            storage.api.bk_base_v4,
            "data_storage_create",
            side_effect=InitDeadlineBeforeSend("deadline expired before send"),
        ):
            with self.assertRaises(InitDeadlineBeforeSend):
                self.run_plugin_init(raise_errors=True)

        self.plugin.refresh_from_db()
        self.assertNotIn("event_storage_create_intent", self.plugin.bkbase_v4_resources)
        self.run_plugin_init()
        self.assertEqual(sum(method == "POST" for method, _, _ in self.writes), 1)

    def test_remote_or_saved_target_wins_on_resume(self):
        for saved_target in (False, True):
            with self.subTest(saved_target=saved_target):
                self.create_phase = "Ok"
                self.configs[BKBASE_V4_FLOW_CONFIG] = {"doris_databases": {"doris_a": "new_db"}}
                self.configs[DORIS_EVENT_PHYSICAL_TABLE_NAME_KEY] = None
                self.configs[DORIS_EVENT_STORAGE_CONFIG_KEY] = {}
                self.plugin.bkbase_v4_resources = {
                    "result_table": self.rt_ref,
                    "result_table_id": self.logical,
                }
                if saved_target:
                    self.plugin.bkbase_v4_resources["physical_targets"] = {"main": "old_db.events"}
                self.plugin.has_storage = False
                self.plugin.save(update_fields=["bkbase_v4_resources", "has_storage"])
                self.storage_resource = None
                self.writes.clear()
                self.set_remote_storage("old_db.events")

                self.run_plugin_init()
                self.run_plugin_init()

                self.assertFalse(any(method == "POST" for method, _, _ in self.writes))
                for _, _, payload in self.writes:
                    self.assertEqual(payload["spec"]["tableInfo"]["physical_table_name"], "old_db.events")
                self.assertEqual(self.configs[DORIS_EVENT_PHYSICAL_TABLE_NAME_KEY], "old_db.events")

    def test_v3_keeps_original_table_name(self):
        with override_settings(BKBASE_API_VERSION="v3"):
            config = EventCollectorEtlHandler(plugin=self.plugin).build_event_storage_config()

        self.assertEqual(config["physical_table_name"], "mapleleaf_1_bklog.events")
