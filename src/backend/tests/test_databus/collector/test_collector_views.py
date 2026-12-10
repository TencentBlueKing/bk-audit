# -*- coding: utf-8 -*-
"""
TencentBlueKing is pleased to support the open source community by making
蓝鲸智云 - 审计中心 (BlueKing - Audit Center) available.
Copyright (C) 2023 THL A29 Limited,
a Tencent company. All rights reserved.
Licensed under the MIT License (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at http://opensource.org/licenses/MIT
Unless required by applicable law or agreed to in writing,
software distributed under the License is distributed on
an "AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND,
either express or implied. See the License for the
specific language governing permissions and limitations under the License.
We undertake not to change the open source license (MIT license) applicable
to the current version of the project delivered to anyone in the future.
"""

from types import SimpleNamespace
from unittest import mock

from rest_framework.exceptions import PermissionDenied
from rest_framework.test import APIRequestFactory

from apps.meta.models import System
from apps.permission.handlers.drf import AnyOfPermissions, InstanceActionPermission
from apps.permission.handlers.service import PermissionService
from core.exceptions import ValidationError
from services.web.databus.collector.views import (
    CollectorsViewSet,
    DataIdEtlViewSet,
    DataIdsViewSet,
)
from services.web.databus.constants import SourcePlatformChoices
from services.web.databus.models import CollectorConfig
from tests.base import TestCase


class DatabusCollectorViewPermissionTest(TestCase):
    def get_permissions(self, view_cls, action):
        view = view_cls()
        view.action = action
        return view.get_permissions()

    def assert_flat_permissions(self, permissions):
        self.assertTrue(permissions)
        self.assertFalse(any(isinstance(permission, list) for permission in permissions))

    def assert_system_edit_permissions(self, permissions):
        self.assertEqual(len(permissions), 1)
        self.assertIsInstance(permissions[0], AnyOfPermissions)

    def test_api_push_actions_use_system_edit_permission_handler(self):
        for action in ["api_push", "create_api_push", "api_push_tail_log"]:
            permissions = self.get_permissions(CollectorsViewSet, action)

            self.assert_flat_permissions(permissions)
            self.assert_system_edit_permissions(permissions)

    def test_api_push_authorizes_the_same_system_as_the_action(self):
        System.objects.create(system_id="system_a", instance_id="system_a", namespace=self.namespace)
        System.objects.create(system_id="system_b", instance_id="system_b", namespace=self.namespace)
        CollectorConfig.objects.create(
            system_id="system_a", bk_biz_id=1, collector_plugin_id=1, collector_config_id=100, collector_config_name="a"
        )
        factory = APIRequestFactory()
        for action, request in (
            ("api_push", factory.get("/api_push/", {"system_id": " system_b ", "collector_config_id": 100})),
            (
                "api_push_tail_log",
                factory.get("/api_push_tail_log/", {"system_id": "system_b", "collector_config_id": 100}),
            ),
            ("create_api_push", factory.post("/create_api_push/?system_id=system_a", {"system_id": "system_b"})),
        ):
            with self.subTest(action=action):
                request.user = SimpleNamespace(username="tester", is_superuser=False)
                view = CollectorsViewSet()
                view.action_map = {request.method.lower(): action}
                view.kwargs = {}
                view.request = view.initialize_request(request)

                def allow_system_a(permission, action, resources=None, raise_exception=False):
                    if [resource.id for resource in resources or []] == ["system_a"]:
                        return True
                    if raise_exception:
                        raise PermissionDenied("denied")
                    return False

                with mock.patch.object(PermissionService, "is_allowed", autospec=True, side_effect=allow_system_a):
                    with self.assertRaises(PermissionDenied):
                        view.check_permissions(view.request)

    def test_collector_info_and_mutation_permissions_are_flat(self):
        info_permissions = self.get_permissions(CollectorsViewSet, "get_collector_info")
        self.assert_flat_permissions(info_permissions)
        self.assertIsInstance(info_permissions[0], AnyOfPermissions)
        self.assertIsInstance(info_permissions[1], InstanceActionPermission)

        for action in ["update_collector", "delete_collector"]:
            permissions = self.get_permissions(CollectorsViewSet, action)

            self.assert_flat_permissions(permissions)
            self.assertIsInstance(permissions[0], AnyOfPermissions)
            self.assertIsInstance(permissions[1], InstanceActionPermission)

    def test_data_id_tail_and_destroy_use_system_edit_permission_handler(self):
        for action in ["tail", "destroy"]:
            permissions = self.get_permissions(DataIdsViewSet, action)

            self.assert_flat_permissions(permissions)
            self.assert_system_edit_permissions(permissions)

    def test_data_id_etl_actions_use_system_edit_permission_handler(self):
        for action in ["create", "field_history"]:
            permissions = self.get_permissions(DataIdEtlViewSet, action)

            self.assert_flat_permissions(permissions)
            self.assert_system_edit_permissions(permissions)

    def test_data_id_list_permission_ignores_foreign_bk_data_id_and_denies_cross_system(self):
        System.objects.create(system_id="system_a", instance_id="system_a", namespace=self.namespace)
        System.objects.create(system_id="system_b", instance_id="system_b", namespace=self.namespace)
        CollectorConfig.objects.create(
            system_id="system_a",
            bk_biz_id=1,
            bk_data_id=100,
            collector_plugin_id=1,
            collector_config_id=-100,
            collector_config_name="source_a",
            source_platform=SourcePlatformChoices.BKBASE,
        )
        request = APIRequestFactory().get("/dataids/", {"system_id": " system_b ", "bk_data_id": "100"})
        request.user = SimpleNamespace(username="tester", is_superuser=False)
        view = DataIdsViewSet()
        view.action_map = {"get": "list"}
        view.action = "list"
        view.kwargs = {}
        view.request = view.initialize_request(request)
        self.assertEqual(view.get_list_system_id(), "system_b")

        checked_ids = []

        def fake_is_allowed(self_perm, action, resources=None, raise_exception=False):
            ids = [resource.id for resource in (resources or [])]
            checked_ids.append((action.id, ids))
            if "system_a" in ids:
                return True
            if raise_exception:
                raise PermissionDenied("denied")
            return False

        with mock.patch.object(PermissionService, "is_allowed", autospec=True, side_effect=fake_is_allowed):
            for permission in view.get_permissions():
                with self.assertRaises(PermissionDenied):
                    permission.has_permission(view.request, view)

        self.assertTrue(checked_ids)
        self.assertTrue(all(ids == ["system_b"] for _, ids in checked_ids), checked_ids)

        missing_req = APIRequestFactory().get("/dataids/", {"bk_data_id": "100"})
        view.request = view.initialize_request(missing_req)
        with self.assertRaises(ValidationError):
            view.get_list_system_id()
