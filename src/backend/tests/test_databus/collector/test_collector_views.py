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

from bk_resource.tasks import run_perform_request
from bk_resource.utils import request as resource_request
from blueapps.utils.local import request_local
from django.contrib.auth import get_user_model
from django.test import override_settings
from django.urls import resolve
from rest_framework.exceptions import PermissionDenied
from rest_framework.test import APIRequestFactory, force_authenticate

from apps.exceptions import ParamsNotValid
from apps.meta.models import System
from apps.permission.handlers.actions import ActionEnum
from apps.permission.handlers.drf import AnyOfPermissions
from apps.permission.handlers.service import PermissionService
from core.exceptions import ValidationError
from services.web.databus.collector import resources
from services.web.databus.collector.views import (
    BKLogCollectorPermission,
    CollectorsViewSet,
    DataIdEtlViewSet,
    DataIdsViewSet,
)
from services.web.databus.constants import SourcePlatformChoices
from services.web.databus.models import CollectorConfig
from services.web.databus.urls import router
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
        info_permissions = self.get_permissions(CollectorsViewSet, "retrieve")
        self.assert_flat_permissions(info_permissions)
        self.assertIsInstance(info_permissions[0], AnyOfPermissions)
        self.assertIsInstance(info_permissions[1], BKLogCollectorPermission)

        for action in ["update", "destroy"]:
            permissions = self.get_permissions(CollectorsViewSet, action)

            self.assert_flat_permissions(permissions)
            self.assertIsInstance(permissions[0], AnyOfPermissions)
            self.assertIsInstance(permissions[1], BKLogCollectorPermission)

    def test_all_registered_collector_actions_have_an_explicit_permission_rule(self):
        actions = {
            action
            for pattern in router.urls
            if pattern.callback.cls is CollectorsViewSet
            for action in pattern.callback.actions.values()
        }
        self.assertTrue({"create", "retrieve", "update", "destroy", "collector_etl", "retry_task"} <= actions)
        for action in actions:
            with self.subTest(action=action):
                self.get_permissions(CollectorsViewSet, action)

        with self.assertRaises(PermissionDenied):
            self.get_permissions(CollectorsViewSet, "unmapped_action")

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


class CollectorWriteRoutePermissionTest(TestCase):
    prefix = "/api/v1/databus/namespaces/audit"
    system_a = "collector_permission_a"
    system_b = "collector_permission_b"
    collector_id = "610"
    data_id = 611

    def setUp(self):
        for system_id in (self.system_a, self.system_b):
            System.objects.create(system_id=system_id, instance_id=system_id, namespace="audit")
        CollectorConfig.objects.create(
            system_id=self.system_b,
            bk_biz_id=1,
            bk_data_id=609,
            collector_plugin_id=1,
            collector_config_id=int(self.collector_id),
            collector_config_name="permission_fixture",
            source_platform=SourcePlatformChoices.BKLOG,
        )
        self.user = get_user_model()(username="collector_permission_user")
        self.grants = set()
        self.checked = []
        self.enterContext(
            mock.patch.object(PermissionService, "is_allowed", autospec=True, side_effect=self.is_allowed)
        )
        self.bklog_auth = self.enterContext(
            mock.patch.object(type(resources.api.bk_log.check_allowed), "bulk_request", side_effect=self.bklog_allowed)
        )
        self.bklog_apply = self.enterContext(
            mock.patch.object(
                type(resources.api.bk_log.get_apply_data),
                "request",
                return_value={"permission": {}, "apply_url": "https://log.example.test/apply"},
            )
        )

    def is_allowed(self, client, action, resources=None, raise_exception=False):
        permission = (action, str(resources[0].id))
        self.checked.append(permission)
        if permission in self.grants:
            return True
        if raise_exception:
            raise PermissionDenied()
        return False

    def bklog_allowed(self, requests):
        actions = {
            action.get_action_id(): action
            for action in (ActionEnum.VIEW_COLLECTION_BK_LOG, ActionEnum.MANAGE_COLLECTION_BK_LOG)
        }
        return [
            {
                actions[action_id].id: (actions[action_id], call["resources"][0]["id"]) in self.grants
                for action_id in call["action_ids"]
            }
            for call in requests
        ]

    def dispatch(self, method, path, payload, **headers):
        path = f"{self.prefix}{path}"
        request = getattr(APIRequestFactory(), method)(path, payload, format="json", **headers)
        force_authenticate(request, self.user)
        match = resolve(path.partition("?")[0])
        with mock.patch.object(request_local, "request", request, create=True):
            return match.func(request, **match.kwargs)

    def test_write_routes_require_edit_permission_before_dispatch(self):
        collection = "/collectors/"
        detail = f"{collection}{self.collector_id}/"
        group = resources.resource.databus.collector
        routes = [
            ("post", collection, group.create_collector),
            ("post", f"{collection}bcs_collector/", group.create_bcs_collector),
            ("post", f"{collection}create_api_push/", group.create_api_push),
            ("put", detail, group.update_collector),
            ("delete", detail, group.delete_collector),
            ("put", f"{detail}update_bcs_collector/", group.update_bcs_collector),
            ("post", f"{detail}collector_etl/", group.collector_etl),
            ("post", f"{detail}retry_task/", resources.api.bk_log.retry_subscript_task),
        ]
        for method, path, route_resource in routes:
            resource_cls = type(route_resource)
            with self.subTest(method=method, path=path), mock.patch.object(
                resource_cls, "request", return_value={"dispatched": True}
            ) as dispatch, mock.patch.object(resource_cls, "delay") as enqueue:
                self.grants = {(ActionEnum.VIEW_SYSTEM, self.system_b)}
                response = self.dispatch(method, path, {"system_id": self.system_b})
                self.assertEqual(response.status_code, 403, response.data)
                response = self.dispatch(method, path, {"system_id": self.system_b}, HTTP_X_ASYNC_TASK="1")
                self.assertEqual(response.status_code, 403, response.data)
                dispatch.assert_not_called()
                enqueue.assert_not_called()

                self.grants.update(
                    {
                        (ActionEnum.EDIT_SYSTEM, self.system_b),
                        (ActionEnum.VIEW_COLLECTION_BK_LOG, self.collector_id),
                        (ActionEnum.MANAGE_COLLECTION_BK_LOG, self.collector_id),
                    }
                )
                response = self.dispatch(method, path, {"system_id": self.system_b})
                self.assertEqual(response.status_code, 200, response.data)
                dispatch.assert_called_once()

    def test_creation_rejects_conflicting_system_ids(self):
        self.grants = {(ActionEnum.EDIT_SYSTEM, self.system_a), (ActionEnum.EDIT_SYSTEM, self.system_b)}
        with mock.patch.object(type(resources.resource.databus.collector.create_collector), "request") as dispatch:
            response = self.dispatch("post", f"/collectors/?system_id={self.system_a}", {"system_id": self.system_b})
        self.assertEqual(response.status_code, 400, response.data)
        self.assertEqual(response.data["code"], ValidationError().code)
        dispatch.assert_not_called()

    def test_update_requires_manage_permission_on_path_collector(self):
        self.grants = {
            (ActionEnum.EDIT_SYSTEM, self.system_b),
            (ActionEnum.VIEW_COLLECTION_BK_LOG, self.collector_id),
        }
        with mock.patch.object(type(resources.resource.databus.collector.update_collector), "request") as dispatch:
            response = self.dispatch("put", f"/collectors/{self.collector_id}/", {})
        self.assertEqual(response.status_code, 403, response.data)
        self.assertEqual(self.checked, [(ActionEnum.EDIT_SYSTEM, self.system_b)])
        calls = self.bklog_auth.call_args.args[0]
        self.assertIn(ActionEnum.MANAGE_COLLECTION_BK_LOG.get_action_id(), calls[0]["action_ids"])
        self.assertEqual(calls[0]["resources"][0]["id"], self.collector_id)
        self.bklog_apply.assert_called_once()
        dispatch.assert_not_called()

    def test_bcs_update_rejects_a_system_id_different_from_the_collector_owner(self):
        self.grants = {
            (ActionEnum.EDIT_SYSTEM, self.system_b),
            (ActionEnum.VIEW_COLLECTION_BK_LOG, self.collector_id),
            (ActionEnum.MANAGE_COLLECTION_BK_LOG, self.collector_id),
        }
        payload = {
            "system_id": self.system_a,
            "bk_biz_id": 1,
            "collector_config_name": "permission_fixture",
            "collector_config_name_en": "permission_fixture",
            "bcs_cluster_id": "fixture",
        }
        with mock.patch.object(resources.api.bk_log, "update_collector_normal") as write:
            response = self.dispatch("put", f"/collectors/{self.collector_id}/update_bcs_collector/", payload)
        self.assertEqual(response.status_code, 400, response.data)
        self.assertEqual(response.data["code"], ValidationError().code)
        self.assertIn((ActionEnum.EDIT_SYSTEM, self.system_b), self.checked)
        write.assert_not_called()

    def test_retrieve_requires_view_permission_on_path_collector(self):
        self.grants = {(ActionEnum.VIEW_SYSTEM, self.system_b)}
        with mock.patch.object(type(resources.resource.databus.collector.get_collector_info), "request") as dispatch:
            response = self.dispatch("get", f"/collectors/{self.collector_id}/", {})
        self.assertEqual(response.status_code, 403, response.data)
        self.assertEqual(self.checked, [(ActionEnum.VIEW_SYSTEM, self.system_b)])
        calls = self.bklog_auth.call_args.args[0]
        self.assertEqual(calls[0]["action_ids"], [ActionEnum.VIEW_COLLECTION_BK_LOG.get_action_id()])
        self.assertEqual(calls[0]["resources"][0]["id"], self.collector_id)
        dispatch.assert_not_called()

    def test_list_and_detail_use_the_same_bklog_authorization(self):
        self.grants = {(ActionEnum.VIEW_SYSTEM, self.system_b), (ActionEnum.VIEW_COLLECTION_BK_LOG, self.collector_id)}
        group = resources.resource.databus.collector
        with mock.patch("apps.permission.handlers.drf.is_backend", return_value=False), mock.patch.object(
            type(group.get_collectors), "request", return_value=[{"collector_config_id": int(self.collector_id)}]
        ), mock.patch.object(type(group.get_collector_info), "request", return_value={"dispatched": True}):
            listing = self.dispatch("get", "/collectors/", {"system_id": self.system_b})
            detail = self.dispatch("get", f"/collectors/{self.collector_id}/", {})

        self.assertEqual(listing.status_code, 200, listing.data)
        self.assertEqual(
            listing.data[0]["permission"],
            {
                ActionEnum.VIEW_COLLECTION_BK_LOG.id: True,
                ActionEnum.MANAGE_COLLECTION_BK_LOG.id: False,
            },
        )
        self.assertEqual(detail.status_code, 200, detail.data)
        self.assertEqual(self.checked, [(ActionEnum.VIEW_SYSTEM, self.system_b)] * 2)
        self.assertEqual(self.bklog_auth.call_count, 2)

    def test_plain_options_requires_view_permission_for_the_requested_system(self):
        paths = (f"/collectors/?system_id={self.system_b}", f"/collectors/{self.collector_id}/")
        for path in paths:
            with self.subTest(path=path):
                self.grants = {(ActionEnum.VIEW_SYSTEM, self.system_a)}
                denied = self.dispatch("options", path, {})
                self.assertEqual(denied.status_code, 403, denied.data)
                self.grants = {(ActionEnum.VIEW_SYSTEM, self.system_b)}
                allowed = self.dispatch("options", path, {})
                self.assertEqual(allowed.status_code, 200, allowed.data)
                self.assertIn("name", allowed.data)
        self.bklog_auth.assert_not_called()

    @override_settings(BKBASE_API_VERSION="v3")
    def test_apply_source_checks_target_before_queue_and_preserves_authorized_binding(self):
        self.grants = {(ActionEnum.VIEW_SYSTEM, self.system_b), (ActionEnum.EDIT_SYSTEM, self.system_a)}
        payload = {"system_id": self.system_b, "bk_data_id": self.data_id}
        group = resources.resource.databus.collector
        with mock.patch.object(run_perform_request, "apply_async") as enqueue, mock.patch.object(
            group, "get_my_data_id_list", return_value=[{"bk_data_id": self.data_id}]
        ) as sources, mock.patch.object(
            group,
            "get_data_id_detail",
            return_value={
                "bk_biz_id": 1,
                "raw_data_alias": "fixture",
                "raw_data_name": "fixture",
                "description": "permission fixture",
            },
        ), mock.patch.object(
            resources.GlobalMetaConfig, "get", return_value=1
        ):
            response = self.dispatch("post", "/data_ids/apply_source/", payload, HTTP_X_ASYNC_TASK="1")
            self.assertEqual(response.status_code, 403, response.data)
            enqueue.assert_not_called()
            response = self.dispatch("post", "/data_ids/apply_source/", payload)
            self.assertEqual(response.status_code, 403, response.data)
            with mock.patch.object(request_local, "request", SimpleNamespace(user=self.user), create=True):
                with self.assertRaises(PermissionDenied):
                    resources.ApplyDataIdSource().request({**payload, "namespace": "audit"})
            sources.assert_not_called()
            self.assertFalse(CollectorConfig.objects.filter(bk_data_id=self.data_id).exists())

            self.grants.add((ActionEnum.EDIT_SYSTEM, self.system_b))
            response = self.dispatch("post", "/data_ids/apply_source/", payload)
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(CollectorConfig.objects.get(bk_data_id=self.data_id).system_id, self.system_b)

    @override_settings(BKBASE_API_VERSION="v3")
    def test_existing_v3_async_rechecks_target_permission_as_submitting_user(self):
        self.grants = {(ActionEnum.EDIT_SYSTEM, self.system_b)}
        payload = {"system_id": self.system_b, "bk_data_id": self.data_id, "username": "untrusted_user"}
        group = resources.resource.databus.collector
        source = {
            "bk_data_id": self.data_id,
            "bk_biz_id": 1,
            "raw_data_alias": "Fixture",
            "raw_data_name": "fixture",
            "description": "permission fixture",
        }
        with mock.patch.object(
            run_perform_request, "apply_async", return_value=SimpleNamespace(id="apply-task")
        ) as enqueue, mock.patch.object(
            type(group.get_my_data_id_list), "request", return_value=[]
        ) as sources, mock.patch.object(
            type(group.get_data_id_detail), "request", return_value=source
        ) as get_detail, mock.patch.object(
            resources.GlobalMetaConfig, "get", return_value=1
        ):
            response = self.dispatch("post", "/data_ids/apply_source/", payload, HTTP_X_ASYNC_TASK="1")
            self.assertEqual(response.status_code, 200, response.data)
            self.assertEqual(response.data, {"task_id": "apply-task"})
            enqueue.assert_called_once()
            worker_args = enqueue.call_args.kwargs["args"]
            self.assertEqual(worker_args[1], self.user.username)
            sources.assert_not_called()

            self.grants.clear()
            with (
                mock.patch.object(request_local, "request", None, create=True),
                mock.patch.object(resource_request.local, "username", None, create=True),
            ):
                with self.assertRaises(PermissionDenied):
                    run_perform_request.run(*worker_args)
                sources.assert_not_called()
                self.assertFalse(CollectorConfig.objects.filter(bk_data_id=self.data_id).exists())

                self.grants.add((ActionEnum.EDIT_SYSTEM, self.system_b))
                with self.assertRaises(ParamsNotValid):
                    run_perform_request.run(*worker_args)
                get_detail.assert_not_called()

                sources.return_value = [{"bk_data_id": self.data_id}]
                self.assertEqual(run_perform_request.run(*worker_args), {"bk_data_id": self.data_id})

            iam_client = PermissionService.is_allowed.call_args.args[0]
            self.assertEqual(iam_client.username, self.user.username)
            get_detail.assert_called_once_with(bk_data_id=self.data_id)

        binding = CollectorConfig.objects.get(bk_data_id=self.data_id)
        self.assertEqual(binding.system_id, self.system_b)
        self.assertEqual(binding.collector_config_name, "Fixture")
