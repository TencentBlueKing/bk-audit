"""IAM 切换后，业务入口与初始化流程不再依赖 V3。"""

from importlib import import_module
from unittest import mock

from django.core.management import call_command
from django.test import SimpleTestCase, override_settings

from apps.meta.constants import IAM_MANAGER_ROLE
from apps.meta.models import System, SystemRole
from apps.meta.resources import SystemRoleListResource
from apps.meta.utils.system import is_system_manager_func
from apps.permission.handlers.actions import ActionEnum
from apps.permission.resources import SystemResource
from services.web.entry.handler.healthz import HealthzHandler
from services.web.risk.whitelist.service import is_platform_admin
from tests.base import TestCase


@override_settings(IAM_PERMISSION_BACKEND="v4", BK_IAM_SYSTEM_ID="audit", BK_IAM_SYSTEM_NAME="Audit")
class IAMBackendCompatibilityTests(SimpleTestCase):
    @mock.patch("apps.permission.resources.api.bk_iam_v4.retrieve_system")
    def test_only_public_system_fields_are_returned(self, retrieve):
        retrieve.return_value = {
            "system_info": {"auth_token": "private"},
            "actions": [{"id": "view_scene"}],
            "resource_types": [{"id": "scene"}],
        }
        self.assertEqual(
            SystemResource().request({}),
            {
                "base_info": {"id": "audit", "name": "Audit"},
                "actions": [{"id": "view_scene"}],
                "resource_types": [{"id": "scene"}],
            },
        )
        retrieve.assert_called_once_with(system_id="audit", fields="resource_types,actions")

    @override_settings(IAM_PERMISSION_BACKEND="v3")
    @mock.patch("apps.permission.resources.Permission")
    def test_v3_system_keeps_sdk_result(self, permission):
        permission.return_value.get_system_info.return_value = {"base_info": {"id": "audit"}}
        self.assertEqual(SystemResource().request({}), {"base_info": {"id": "audit"}})

    @mock.patch("apps.permission.handlers.iam_v4.IAMV4Permission.has_action_any_permission", return_value=True)
    def test_whitelist_checks_platform_permission_through_v4(self, check):
        self.assertTrue(is_platform_admin("tester"))
        check.assert_called_once_with(ActionEnum.MANAGE_PLATFORM)

    @mock.patch("apps.permission.management.commands.iam_migrate.IAMMigrator")
    def test_legacy_initialization_skips_model_and_group_creation(self, migrator):
        call_command("iam_migrate")
        migrator.assert_not_called()
        registry = mock.Mock()
        migration = import_module("services.web.scene.migrations.0009_backfill_scene_iam_groups")
        migration.backfill_scene_iam_groups(registry, None)
        registry.get_model.assert_not_called()

    @mock.patch("services.web.entry.handler.healthz.bkbase_clean")
    def test_health_probe_selects_configured_iam(self, clean):
        api = self.enterContext(mock.patch("services.web.entry.handler.healthz.api", new=mock.Mock()))
        for backend in ("v3", "v4"):
            with self.subTest(backend=backend), self.settings(IAM_PERMISSION_BACKEND=backend):
                api.reset_mock()
                HealthzHandler.__new__(HealthzHandler).check_api()
                if backend == "v4":
                    api.bk_iam.get_systems.assert_not_called()
                    api.bk_iam_v4.list_system.assert_called_once_with(page=1, page_size=1, _is_backend=True)
                else:
                    api.bk_iam.get_systems.assert_called_once_with(_is_backend=True)
                    api.bk_iam_v4.list_system.assert_not_called()


class SystemManagerCompatibilityTests(TestCase):
    def test_switch_ignores_v3_roles_without_deleting_them_or_local_managers(self):
        legacy = System.objects.create(system_id="legacy", instance_id="legacy", namespace=self.namespace)
        local = System.objects.create(
            system_id="local", instance_id="local", namespace=self.namespace, managers=["alice"]
        )
        role = {"system_id": legacy.system_id, "role": IAM_MANAGER_ROLE, "username": "alice"}
        SystemRole.objects.create(**role)
        for backend in ("v3", "v4", "v3"):
            with self.subTest(backend=backend), self.settings(IAM_PERMISSION_BACKEND=backend):
                allow_legacy = backend == "v3"
                self.assertEqual(System.is_manager("legacy", "alice"), allow_legacy)
                self.assertTrue(System.is_manager("local", "alice"))
                self.assertCountEqual(
                    System.get_managed_system_ids("alice"), ["legacy", "local"] if allow_legacy else ["local"]
                )
                self.assertEqual(System.objects.get(pk=legacy.pk).managers_list, ["alice"] if allow_legacy else [])
                self.assertEqual(System.objects.get(pk=local.pk).managers_list, ["alice"])
                self.assertEqual(
                    SystemRoleListResource().request({"system_id": "legacy", "role": IAM_MANAGER_ROLE}),
                    [role] if allow_legacy else [],
                )
                check = is_system_manager_func(["legacy", "local"], "alice")
                self.assertEqual(check("legacy"), allow_legacy)
                self.assertTrue(check("local"))
