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
from unittest.mock import patch
from urllib.parse import urlencode

from django.urls import resolve
from rest_framework.exceptions import PermissionDenied
from rest_framework.test import APIRequestFactory, force_authenticate

from apps.meta.models import ResourceType, System
from apps.notice.models import NoticeGroup
from apps.permission.handlers.actions import ActionEnum
from core.exceptions import PermissionException
from services.web.analyze.constants import ControlTypeChoices
from services.web.analyze.models import Control, ControlVersion
from services.web.scene.constants import BindingType, ResourceVisibilityType
from services.web.scene.models import ResourceBinding, ResourceBindingScene, Scene
from services.web.strategy_v2.constants import StrategyStatusChoices, StrategyType
from services.web.strategy_v2.models import Strategy, StrategyTag
from services.web.strategy_v2.resources import CreateStrategy
from tests.base import TestCase


class TestWriteAuthorization(TestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.grants = set()
        self.user = SimpleNamespace(username="test-user", is_authenticated=True)
        self.enterContext(
            patch(
                "services.web.strategy_v2.permissions.get_local_request",
                return_value=SimpleNamespace(user=self.user, COOKIES={}),
            )
        )
        self.scene = Scene.objects.create(name="authorized synthetic scene")
        self.other_scene = Scene.objects.create(name="other synthetic scene")
        control = Control.objects.create(
            control_id="authz-test-control",
            control_name="Authorization test",
            control_type_id=ControlTypeChoices.BKM.value,
        )
        ControlVersion.objects.create(control_id=control.control_id, control_version=1)
        self.group = NoticeGroup.objects.create(
            group_name="synthetic processors", group_member=["test-user"], notice_config=[{"msg_type": "mail"}]
        )
        self.bind(self.group.group_id, self.scene, ResourceVisibilityType.NOTICE_GROUP)
        self.strategy_path = f"/api/v1/namespaces/{self.namespace}/strategy/"
        create_route = next(
            route
            for route in resolve(self.strategy_path).func.cls.resource_routes
            if route.method == "POST" and not route.endpoint
        )
        self.controller = self.enterContext(patch(f"{create_route.resource_class.__module__}.call_controller"))
        self.delay = self.enterContext(patch("bk_resource.base.Resource.delay"))
        self.enterContext(patch("apps.permission.handlers.service.PermissionService.is_allowed", self.is_allowed))
        self.enterContext(patch("apps.permission.handlers.service.PermissionService.grant_creator_action"))

    def grant(self, action, resource_id=None):
        self.grants.add((action.id, str(resource_id) if resource_id is not None else None))

    def is_allowed(self, action, resources=None, raise_exception=False):
        ids = [str(item.id) for item in resources] if resources else [None]
        allowed = all((action.id, resource_id) in self.grants for resource_id in ids)
        if not allowed and raise_exception:
            raise PermissionDenied("synthetic denial")
        return allowed

    def send(self, method, path, body=None, *, async_task=False, **query):
        match = resolve(path)
        url = f"{path}?{urlencode(query)}" if query else path
        request = getattr(self.factory, method)(url, body or {}, format="json")
        if async_task:
            request.META["HTTP_X_ASYNC_TASK"] = "true"
        force_authenticate(request, user=self.user)
        return match.func(request, **match.kwargs)

    @staticmethod
    def bind(resource_id, scene, resource_type=ResourceVisibilityType.STRATEGY):
        binding = ResourceBinding.objects.create(
            resource_type=resource_type, resource_id=str(resource_id), binding_type=BindingType.SCENE_BINDING
        )
        ResourceBindingScene.objects.create(binding=binding, scene=scene)
        return binding

    def strategy_payload(self, name, *, platform=False, draft=False):
        payload = {
            "namespace": self.namespace,
            "strategy_name": name,
            "binding_type": BindingType.PLATFORM_BINDING if platform else BindingType.SCENE_BINDING,
            "control_id": "authz-test-control",
            "control_version": 1,
            "strategy_type": StrategyType.MODEL.value,
            "is_draft": draft,
            "configs": {
                "agg_condition": [],
                "agg_dimension": [],
                "agg_interval": 60,
                "algorithms": [{"method": "gt", "threshold": 1}],
                "detects": {"count": 1, "alert_window": 1},
            },
            "tags": [],
            "notice_groups": [],
            "processor_groups": [self.group.group_id],
            "description": "",
            "risk_title": "synthetic risk",
        }
        if platform:
            payload["dispatch_rules"] = [
                {
                    "rule_name": "default",
                    "conditions": {},
                    "target_scene_id": self.scene.scene_id,
                    "processor": [self.group.group_id],
                    "follower": [],
                }
            ]
        else:
            payload["scene_id"] = self.scene.scene_id
        return payload

    def assert_no_strategy_side_effects(self, before):
        self.assertEqual(Strategy.objects.count(), before)
        self.controller.assert_not_called()
        self.delay.assert_not_called()

    def test_scope_conflicts_are_rejected_at_the_write_routes(self):
        self.grant(ActionEnum.CREATE_STRATEGY, self.scene.scene_id)
        self.grant(ActionEnum.MANAGE_SCENE, self.scene.scene_id)
        self.grant(ActionEnum.CREATE_RULE, self.scene.scene_id)
        self.grant(ActionEnum.EDIT_RULE, self.scene.scene_id)
        self.grant(ActionEnum.CREATE_PA, self.scene.scene_id)
        self.grant(ActionEnum.CREATE_NOTICE_GROUP, self.scene.scene_id)
        self.grant(ActionEnum.CREATE_LINK_TABLE, self.scene.scene_id)
        prefix = f"/api/v1/namespaces/{self.namespace}"
        paths = [
            ("post", self.strategy_path),
            ("post", f"{prefix}/tool/scene/"),
            ("post", f"{prefix}/link_table/"),
            ("post", "/api/v1/notice_groups/"),
            ("post", "/api/v1/process_applications/"),
            ("post", "/api/v1/risk_rules/"),
            ("put", "/api/v1/risk_rules/set_priority_index/"),
            ("post", "/bkvision/api/v1/panel/scene/"),
            ("post", "/bkvision/api/v1/panel/scene/group/"),
            ("post", "/bkvision/api/v1/panel/scene/group/order/"),
            ("post", "/bkvision/api/v1/panel/scene/group/item/order/"),
        ]
        before = Strategy.objects.count()
        for method, path in paths:
            with self.subTest(path=path):
                response = self.send(
                    method, path, {"scene_id": self.other_scene.scene_id}, async_task=True, scene_id=self.scene.scene_id
                )
                self.assertEqual(response.status_code, 400, response.data)
                self.assertIn("权限校验目标", str(response.data))
                self.assertIn("scene_id", str(response.data))
        self.assert_no_strategy_side_effects(before)

    def test_platform_strategy_requires_platform_permission_before_any_write(self):
        self.grant(ActionEnum.CREATE_STRATEGY, self.scene.scene_id)
        before = Strategy.objects.count()
        for draft in (False, True):
            with self.subTest(draft=draft):
                payload = self.strategy_payload("platform denied", platform=True, draft=draft)
                response = self.send("post", self.strategy_path, payload, async_task=True)
                self.assertEqual(response.status_code, 403, response.data)
                with self.assertRaises(PermissionDenied):
                    CreateStrategy().request(payload)
        self.assert_no_strategy_side_effects(before)

    def test_direct_platform_resource_denies_missing_request_identity(self):
        self.grant(ActionEnum.MANAGE_PLATFORM)
        before = Strategy.objects.count()
        payload = self.strategy_payload("no user context", platform=True)
        with patch("services.web.strategy_v2.permissions.get_local_request", return_value=None):
            with self.assertRaises(PermissionException):
                CreateStrategy().request(payload)
        self.assert_no_strategy_side_effects(before)

    def test_platform_maintenance_requires_platform_permission_including_legacy_draft(self):
        strategy = Strategy.objects.create(
            namespace=self.namespace, strategy_name="legacy global draft", status=StrategyStatusChoices.DRAFT
        )
        self.grant(ActionEnum.EDIT_STRATEGY, strategy.strategy_id)
        self.grant(ActionEnum.DELETE_STRATEGY, strategy.strategy_id)
        path = f"{self.strategy_path}{strategy.strategy_id}/"
        operations = [
            ("put", path, {"strategy_name": "forbidden", "is_draft": True}),
            ("put", path, self.strategy_payload("forbidden submit", platform=True)),
            ("post", f"{path}toggle/", {"toggle": True}),
            ("put", f"{path}retry/", {}),
            ("delete", path, {}),
            (
                "put",
                f"/api/v1/meta/namespaces/{self.namespace}/tags/bindings/",
                {"resource_type": "strategy", "resource_id": str(strategy.strategy_id), "tags": ["forbidden"]},
            ),
        ]
        before = Strategy.objects.count()
        for method, url, body in operations:
            with self.subTest(method=method, url=url):
                response = self.send(method, url, body)
                self.assertEqual(response.status_code, 403, response.data)
        strategy.refresh_from_db()
        self.assertEqual(strategy.strategy_name, "legacy global draft")
        self.assertFalse(StrategyTag.objects.filter(strategy_id=strategy.strategy_id).exists())
        self.assert_no_strategy_side_effects(before)

    def test_scene_create_draft_clone_and_maintenance(self):
        self.grant(ActionEnum.CREATE_STRATEGY, self.scene.scene_id)
        self.grant(ActionEnum.LIST_STRATEGY, self.scene.scene_id)
        created = self.send("post", self.strategy_path, self.strategy_payload("source strategy"))
        self.assertEqual(created.status_code, 200, created.data)
        source_path = f"{self.strategy_path}{created.data['strategy_id']}/"
        fetched = self.send("get", source_path)
        self.assertEqual(fetched.status_code, 200, fetched.data)
        draft = self.send(
            "post", self.strategy_path, self.strategy_payload(f"{fetched.data['strategy_name']} copy", draft=True)
        )
        self.assertEqual(draft.status_code, 200, draft.data)
        strategy_id = draft.data["strategy_id"]
        strategy = Strategy.objects.get(strategy_id=strategy_id)
        self.assertEqual(strategy.status, StrategyStatusChoices.DRAFT)
        self.controller.assert_called_once()
        self.grant(ActionEnum.EDIT_STRATEGY, strategy_id)
        self.grant(ActionEnum.DELETE_STRATEGY, strategy_id)
        path = f"{self.strategy_path}{strategy_id}/"
        saved = self.send("put", path, {"strategy_name": "saved copy", "is_draft": True})
        self.assertEqual(saved.status_code, 200, saved.data)
        self.controller.assert_called_once()
        payload = self.strategy_payload("saved copy")
        payload.pop("binding_type")
        payload.pop("scene_id")
        submitted = self.send("put", path, payload)
        self.assertEqual(submitted.status_code, 200, submitted.data)
        self.assertEqual(self.controller.call_count, 2)
        deleted = self.send("delete", path)
        self.assertEqual(deleted.status_code, 200, deleted.data)
        self.assertFalse(Strategy.objects.filter(strategy_id=strategy_id).exists())

    def test_platform_administrator_can_create_and_edit_platform_strategy(self):
        self.grant(ActionEnum.MANAGE_PLATFORM)
        payload = self.strategy_payload("platform allowed", platform=True)
        response = self.send("post", self.strategy_path, payload)
        self.assertEqual(response.status_code, 200, response.data)
        strategy_id = response.data["strategy_id"]
        self.assertTrue(
            ResourceBinding.objects.filter(
                resource_type=ResourceVisibilityType.STRATEGY,
                resource_id=str(strategy_id),
                binding_type=BindingType.PLATFORM_BINDING,
            ).exists()
        )
        Strategy.objects.filter(strategy_id=strategy_id).update(status=StrategyStatusChoices.DISABLED)
        payload.pop("binding_type")
        payload["strategy_name"] = "edited platform strategy"
        updated = self.send("put", f"{self.strategy_path}{strategy_id}/", payload)
        self.assertEqual(updated.status_code, 200, updated.data)
        self.assertEqual(Strategy.objects.get(strategy_id=strategy_id).strategy_name, "edited platform strategy")

    def test_resource_type_uses_actual_system_and_path(self):
        mine = System.objects.create(
            system_id="owned", instance_id="owned", namespace=self.namespace, managers=["test-user"]
        )
        other = System.objects.create(system_id="other", instance_id="other", namespace=self.namespace)
        item = ResourceType.objects.create(system_id=other.system_id, resource_type_id="item", unique_id="other:item")
        base = f"/api/v1/meta/namespaces/{self.namespace}/resource_types/"
        response = self.send("post", base, {"system_id": other.system_id}, system_id=mine.system_id)
        self.assertEqual(response.status_code, 400, response.data)
        response = self.send("delete", f"{base}{item.unique_id}/", system_id=mine.system_id)
        self.assertEqual(response.status_code, 400, response.data)
        self.assertTrue(ResourceType.objects.filter(unique_id=item.unique_id).exists())
        self.delay.assert_not_called()

    def test_unknown_tag_type_and_unauthorized_system_creation_are_rejected(self):
        response = self.send(
            "put", f"/api/v1/meta/namespaces/{self.namespace}/tags/bindings/", {"resource_type": "invalid"}
        )
        self.assertEqual(response.status_code, 400, response.data)
        before = System.objects.count()
        response = self.send("post", f"/api/v1/meta/namespaces/{self.namespace}/systems/", {"name": "denied"})
        self.assertEqual(response.status_code, 403, response.data)
        self.assertEqual(System.objects.count(), before)
