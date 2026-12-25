"""严格部署仅为事件新建检查目标库，存量目标和未知请求不修复。"""
from copy import deepcopy
from types import SimpleNamespace
from unittest import mock

from django.test import SimpleTestCase

from services.web.bkbase.constants import BKBASE_V4_FLOW_CONFIG
from services.web.bkbase.exceptions import BKBaseResourceMappingError
from services.web.databus.constants import DORIS_EVENT_PHYSICAL_TABLE_NAME_KEY
from services.web.entry.init.deploy_storage import DeployStorage


class StrictDeployDorisTargetTests(SimpleTestCase):
    def setUp(self):
        self.deployment = DeployStorage.__new__(DeployStorage)
        self.deployment.doris = {"default": {"pre_defined_extra_config": {"bkbase_cluster_id": "local-alias"}}}
        self.deployment.v4_config = {"default": {"flow_config": {}}}
        self.mapping = {"doris": {"local-alias": {"name": "real-doris"}}}
        self.saved = {}
        self.enterContext(
            mock.patch(
                "services.web.entry.init.deploy_storage.GlobalMetaConfig.get",
                side_effect=lambda key, **kwargs: self.saved.get(key, kwargs.get("default")),
            )
        )
        self.plugins = self.enterContext(
            mock.patch("services.web.entry.init.deploy_storage.CollectorPlugin.objects.filter")
        )
        self.plugins.return_value.first.return_value = None

    def test_fresh_event_requires_database_before_declaration_import(self):
        for event in (None, SimpleNamespace(has_storage=False, bkbase_v4_resources={})):
            with self.subTest(event=event):
                self.plugins.return_value.first.return_value = event
                with self.assertRaisesRegex(BKBaseResourceMappingError, r"doris_databases\.real-doris"):
                    self.deployment._check_new_event_database(self.mapping)

    def test_fresh_event_uses_existing_profile_without_repairing_it_from_declaration(self):
        self.deployment.v4_config["default"]["flow_config"] = {"doris_databases": {"real-doris": "declared"}}
        self.saved[BKBASE_V4_FLOW_CONFIG] = {}
        with self.assertRaisesRegex(BKBaseResourceMappingError, r"doris_databases\.real-doris"):
            self.deployment._check_new_event_database(self.mapping)
        self.saved[BKBASE_V4_FLOW_CONFIG] = {"doris_databases": {"real-doris": "existing"}}
        self.deployment._check_new_event_database(self.mapping)
        self.assertEqual(self.saved[BKBASE_V4_FLOW_CONFIG], {"doris_databases": {"real-doris": "existing"}})

    def test_existing_physical_target_does_not_require_new_database_mapping(self):
        self.saved[DORIS_EVENT_PHYSICAL_TABLE_NAME_KEY] = "legacy_table"
        self.deployment._check_new_event_database(self.mapping)
        self.plugins.assert_not_called()
        self.assertEqual(self.saved[DORIS_EVENT_PHYSICAL_TABLE_NAME_KEY], "legacy_table")

    def test_existing_storage_or_unknown_create_intent_preserves_original_target(self):
        registrations = (
            (True, {}),
            (False, {"storages": {"main": {"name": "existing"}}}),
            (False, {"physical_targets": {"main": "audit.events"}}),
            (False, {"event_storage_create_intent": {"ref": {"name": "pending"}}}),
        )
        for has_storage, resources in registrations:
            with self.subTest(resources=resources):
                before = deepcopy(resources)
                self.plugins.return_value.first.return_value = SimpleNamespace(
                    has_storage=has_storage, bkbase_v4_resources=resources
                )
                self.deployment._check_new_event_database(self.mapping)
                self.assertEqual(resources, before)
