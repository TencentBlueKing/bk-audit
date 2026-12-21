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

from bk_resource.exceptions import APIRequestError
from django.test import override_settings
from django.urls import resolve
from rest_framework.exceptions import PermissionDenied
from rest_framework.test import APIRequestFactory, force_authenticate

from apps.meta.constants import SystemAuditStatusEnum
from apps.meta.models import System
from apps.permission.handlers.actions import ActionEnum
from services.web.common.constants import ScopeType
from services.web.common.scope_permission import ScopeContext
from services.web.scene.constants import BindingType, ResourceVisibilityType
from services.web.scene.models import (
    ResourceBinding,
    ResourceBindingScene,
    Scene,
    SceneDataTable,
)
from services.web.strategy_v2 import resources, rt_preview
from services.web.strategy_v2.constants import StrategyStatusChoices
from services.web.strategy_v2.models import LinkTable, Strategy
from tests.base import TestCase


@override_settings(ROOT_URLCONF="services.web.urls", BKBASE_API_VERSION="v3")
class TestRTPreviewPermissions(TestCase):
    first_rt = "7_scene_table"
    other_rt = "8_other_scene_table"
    personal_rt = "9_personal_table"
    log_rt = "7_bklog_audit"
    sample = {"field": "synthetic sample"}

    def setUp(self):
        self.factory = APIRequestFactory()
        self.grants = set()
        self.scene = Scene.objects.create(name="rt-preview-scene")
        self.other_scene = Scene.objects.create(name="rt-preview-other-scene")
        SceneDataTable.objects.create(scene=self.scene, table_id=self.first_rt)
        SceneDataTable.objects.create(scene=self.other_scene, table_id=self.other_rt)
        self.enterContext(patch.object(rt_preview.PermissionService, "is_allowed", side_effect=self._is_allowed))
        self.query = self.enterContext(
            patch.object(resources.bkbase_query, "query_sync", return_value={"list": [self.sample]})
        )
        self.metadata = self.enterContext(
            patch.object(
                resources.bkbase_metadata,
                "get_result_table",
                side_effect=lambda result_table_id: {"result_table_id": result_table_id},
            )
        )
        self.enterContext(
            patch.object(
                resources.bkbase_metadata,
                "get_source_capabilities",
                return_value={"hdfs_dimensions": [], "redis": False, "hdfs_unknown": False, "channel": True},
            )
        )
        self.personal_v3 = self.enterContext(
            patch.object(rt_preview.bkbase_permissions, "user_auth_check", return_value=False)
        )
        self.personal_v4 = self.enterContext(
            patch.object(rt_preview.bkbase_permissions, "check_current_user_result_tables", return_value=[])
        )
        self.project_v3 = self.enterContext(
            patch.object(
                rt_preview.bkbase_permissions,
                "project_data_batch_check",
                return_value={"permissions": [self.first_rt], "no_permissions": []},
            )
        )
        self.project_v4 = self.enterContext(
            patch.object(rt_preview.bkbase_permissions, "list_queryable_result_tables", return_value=[])
        )
        self.project_grant = self.enterContext(patch.object(rt_preview.bkbase_permissions, "project_data_batch_add"))
        self.collector = self.enterContext(
            patch.object(rt_preview.CollectorPlugin, "build_collector_rt", return_value=self.log_rt)
        )
        self.scene_scope = self.enterContext(patch("services.web.common.scope_permission.ScopePermission"))
        self.scope_systems = self.scene_scope.return_value.get_system_ids_for_scope
        self.scope_systems.return_value = []

    def _create_system(self, system_id, *, audit_status=SystemAuditStatusEnum.ACCESSED, namespace=None):
        System.objects.create(
            namespace=namespace or self.namespace, system_id=system_id, instance_id=system_id, audit_status=audit_status
        )

    def _is_allowed(self, action, resources, raise_exception=False):
        target = resources[0] if resources else None
        grant = (action.id, target.type, str(target.id)) if target else (action.id, None, None)
        allowed = grant in self.grants
        if not allowed and raise_exception:
            raise PermissionDenied()
        return allowed

    def _grant(self, action, resource_type=None, resource_id=None):
        self.grants.add((action.id, resource_type, str(resource_id) if resource_id is not None else None))

    def _bind(self, resource_id, resource_type, scene=None):
        binding = ResourceBinding.objects.create(
            resource_type=resource_type,
            resource_id=str(resource_id),
            binding_type=BindingType.SCENE_BINDING if scene else BindingType.PLATFORM_BINDING,
        )
        if scene:
            ResourceBindingScene.objects.create(binding=binding, scene=scene)

    def _strategy(self, scene=None, status=StrategyStatusChoices.DISABLED, legacy=False):
        strategy = Strategy.objects.create(namespace=self.namespace, strategy_name="rt-preview-strategy", status=status)
        if not legacy:
            self._bind(strategy.strategy_id, ResourceVisibilityType.STRATEGY, scene)
        return strategy.strategy_id

    def _link(self, namespace=None, uid=None, version=1, table_id=None, table_type="BizRt"):
        link = LinkTable.objects.create(
            namespace=namespace or self.namespace,
            **({"uid": uid} if uid is not None else {}),
            version=version,
            name="rt-preview",
            config={
                "links": [
                    {
                        "left_table": {
                            "rt_id": table_id or self.first_rt,
                            "table_type": table_type,
                            "system_ids": ["system-a"],
                        }
                    }
                ]
            },
        )
        if uid is None:
            self._bind(link.uid, ResourceVisibilityType.LINK_TABLE, self.scene)
        return link.uid

    def _request(self, url_namespace=None, authenticated=True, headers=None, **overrides):
        params = dict(
            preview_context="strategy",
            binding_type="scene_binding",
            scene_id=self.scene.scene_id,
            table_type="BizRt",
            table_id=self.first_rt,
        )
        params.update(overrides)
        path = f"/api/v1/namespaces/{url_namespace or self.namespace}/strategy_table/rt_last_data/"
        match = resolve(path)
        query = {key: value for key, value in params.items() if value is not None}
        request = self.factory.get(path, query, **(headers or {}))
        if authenticated:
            force_authenticate(request, user=SimpleNamespace(username="preview-user", is_authenticated=True))
        return match.func(request, **match.kwargs)

    def _allow(self, **params):
        self.query.reset_mock()
        response = self._request(**params)
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data, {"last_data": [self.sample]})
        self.query.assert_called_once()
        self.project_grant.assert_not_called()
        return self.query.call_args.kwargs["sql"]

    def _deny(self, status=403, **params):
        self.query.reset_mock()
        self.metadata.reset_mock()
        response = self._request(**params)
        self.assertEqual(response.status_code, status, response.data)
        self.query.assert_not_called()
        self.metadata.assert_not_called()
        self.project_grant.assert_not_called()

    def test_scene_strategy_create_and_edit(self):
        self._grant(ActionEnum.CREATE_STRATEGY, "scene", self.scene.scene_id)
        self.assertIn("ORDER BY dteventtimestamp DESC LIMIT 5", self._allow())
        strategy_id = self._strategy(self.scene)
        self._deny(strategy_id=strategy_id)
        self._grant(ActionEnum.EDIT_STRATEGY, "strategy", strategy_id)
        self._allow(strategy_id=strategy_id, scene_id=None, table_type="BuildIn")

    def test_scene_does_not_follow_table_or_conflicting_context(self):
        strategy_id = self._strategy(self.scene)
        self._grant(ActionEnum.CREATE_STRATEGY, "scene", self.scene.scene_id)
        self._grant(ActionEnum.EDIT_STRATEGY, "strategy", strategy_id)
        self._deny(table_id=self.other_rt)
        self._deny(strategy_id=strategy_id, scene_id=self.other_scene.scene_id, table_id=self.other_rt)
        self._deny(404, strategy_id=strategy_id, url_namespace="another-namespace")
        self._deny(400, namespace="another-namespace")

    def test_list_and_delete_strategy_permissions_do_not_allow_preview(self):
        strategy_id = self._strategy(self.scene)
        self._grant(ActionEnum.LIST_STRATEGY, "scene", self.scene.scene_id)
        self._grant(ActionEnum.DELETE_STRATEGY, "strategy", strategy_id)
        self._deny()
        self._deny(strategy_id=strategy_id)

    def test_link_create_and_edit_can_preview_each_new_selection_in_scope(self):
        uid = self._link()
        self._grant(ActionEnum.CREATE_LINK_TABLE, "scene", self.scene.scene_id)
        self._allow(preview_context="link_table")
        self._deny(preview_context="link_table", link_table_uid=uid)
        self._grant(ActionEnum.EDIT_LINK_TABLE, "link_table", uid)
        SceneDataTable.objects.create(scene=self.scene, table_id=self.personal_rt)
        self._allow(preview_context="link_table", link_table_uid=uid, scene_id=None)
        self._allow(preview_context="link_table", link_table_uid=uid, scene_id=None, table_id=self.personal_rt)
        self._deny(preview_context="link_table", link_table_uid=uid, scene_id=self.other_scene.scene_id)
        self._deny(preview_context="link_table", link_table_uid=uid, scene_id=None, table_id=self.other_rt)

    def test_link_preview_preserves_stored_hyphenated_uid(self):
        uid = self._link(uid="12345678-1234-4234-9234-123456789abc")
        self._bind(uid, ResourceVisibilityType.LINK_TABLE, self.scene)
        self._grant(ActionEnum.EDIT_LINK_TABLE, "link_table", uid)
        self._allow(preview_context="link_table", link_table_uid=uid, scene_id=None)

    def test_strategy_link_preview_requires_exact_version_and_table_membership(self):
        uid = self._link()
        self._link(uid=uid, version=2, table_id=self.other_rt)
        self._grant(ActionEnum.CREATE_STRATEGY, "scene", self.scene.scene_id)
        args = {"link_table_uid": uid, "link_table_version": 1}
        self._deny(**args)
        self._grant(ActionEnum.VIEW_LINK_TABLE, "link_table", uid)
        self._allow(**args)
        self._deny(link_table_uid=uid, link_table_version=2)
        self._deny(link_table_uid=uid, link_table_version=2, table_id=self.other_rt)
        self._deny(404, link_table_uid=uid, link_table_version=3)

    def test_personal_v3_uses_current_user_and_applies_to_both_editors(self):
        self._grant(ActionEnum.CREATE_STRATEGY, "scene", self.scene.scene_id)
        self._grant(ActionEnum.CREATE_LINK_TABLE, "scene", self.scene.scene_id)
        personal = {"table_id": self.personal_rt, "table_type": "MineBizRt"}
        self._deny(**personal)
        self.personal_v3.assert_called_with(
            user_id="preview-user", action_id="result_table.query_data", object_id=self.personal_rt
        )
        self.personal_v3.return_value = True
        self._allow(**personal)
        self._allow(preview_context="link_table", **personal)
        self.personal_v3.return_value = False
        self._deny(preview_context="link_table", **personal)

    @override_settings(BKBASE_API_VERSION="v4")
    def test_personal_v4_uses_exact_grant_and_survives_authorization_failure(self):
        self._grant(ActionEnum.CREATE_STRATEGY, "scene", self.scene.scene_id)
        args = {"table_type": "MineBizRt", "table_id": self.personal_rt}
        self.personal_v4.return_value = [{"object_id": self.other_rt, "result": True}]
        self._deny(**args)
        self.personal_v4.return_value = [{"object_id": self.personal_rt, "result": True}]
        self._allow(**args)
        self.personal_v4.assert_called_with([self.personal_rt])
        self.personal_v4.side_effect = APIRequestError("synthetic authorization failure")
        self._deny(**args)

    def test_personal_table_already_authorized_by_scene_needs_no_personal_query(self):
        self._grant(ActionEnum.CREATE_STRATEGY, "scene", self.scene.scene_id)
        self._allow(table_type="MineBizRt")
        self.personal_v3.assert_not_called()

    def test_platform_v3_requires_platform_action_and_project_grant(self):
        args = {"binding_type": "platform_binding", "scene_id": None, "table_type": "MineBizRt"}
        self._grant(ActionEnum.CREATE_STRATEGY, "scene", self.scene.scene_id)
        self._deny(**args)
        self._grant(ActionEnum.MANAGE_PLATFORM)
        self._allow(**args)
        for strategy_id in (
            self._strategy(),
            self._strategy(status=StrategyStatusChoices.DRAFT, legacy=True),
        ):
            with self.subTest(strategy_id=strategy_id):
                self._allow(strategy_id=strategy_id, **args)
        self._deny(strategy_id=self._strategy(self.scene), **args)
        self.project_v3.return_value = {"permissions": [self.first_rt], "no_permissions": [self.first_rt]}
        self._deny(**args)
        self.project_v3.return_value = {"permissions": self.first_rt}
        self._deny(**args)
        self.personal_v3.assert_not_called()

    @override_settings(BKBASE_API_VERSION="v4")
    def test_platform_v4_checks_only_the_linked_bottom_table(self):
        project_catalog = self.enterContext(patch.object(rt_preview.bkbase_permissions, "get_project_data"))
        uid = self._link()
        args = {"link_table_uid": uid, "link_table_version": 1, "binding_type": "platform_binding", "scene_id": None}
        self._grant(ActionEnum.MANAGE_PLATFORM)
        self._grant(ActionEnum.VIEW_LINK_TABLE, "link_table", uid)
        self._deny(**args)
        self.project_v4.return_value = [{"result_table_id": self.first_rt}]
        self._allow(**args)
        self.project_v4.side_effect = APIRequestError("synthetic authorization failure")
        self._deny(**args)
        for call in self.project_v4.call_args_list:
            self.assertEqual(call.args, ([self.first_rt],))
            self.assertEqual(call.kwargs, {})
        project_catalog.assert_not_called()
        self.personal_v4.assert_not_called()

    def test_scene_operation_log_requires_selected_systems_in_search_scope_and_namespace(self):
        self._grant(ActionEnum.CREATE_LINK_TABLE, "scene", self.scene.scene_id)
        self._create_system("system-a")
        self._create_system("system-b")
        self._create_system("system-pending", audit_status=SystemAuditStatusEnum.PENDING)
        self._create_system("system-outside-scene")
        self._create_system("system-other-namespace", namespace="another-namespace")
        self.scope_systems.return_value = ["system-a", "system-b", "system-pending", "system-other-namespace"]
        args = {"table_type": "EventLog", "table_id": self.log_rt, "preview_context": "link_table"}
        sql = self._allow(system_ids="system-a", **args)
        self.assertIn("system_id IN ('system-a')", sql)
        self.assertNotIn("system-b", sql)
        self.scene_scope.assert_called_once_with("preview-user")
        self.scope_systems.assert_called_once_with(ScopeContext(ScopeType.SCENE, str(self.scene.scene_id)))
        for system_id in ("system-pending", "system-outside-scene", "system-other-namespace"):
            with self.subTest(system_id=system_id):
                self._deny(system_ids=f"system-a,{system_id}", **args)
        self._deny(**args)
        self._deny(table_type="MineBizRt", table_id=self.log_rt)
        self._deny(table_type="EventLog", table_id="7_bklog_old", system_ids="system-a")

    def test_platform_operation_log_uses_current_namespace_and_selected_systems(self):
        self._grant(ActionEnum.MANAGE_PLATFORM)
        self._create_system("system-a")
        self._create_system("system-b", namespace="another-namespace")
        self._create_system("system-pending", audit_status=SystemAuditStatusEnum.PENDING)
        args = {
            "table_type": "EventLog",
            "table_id": self.log_rt,
            "binding_type": "platform_binding",
            "scene_id": None,
        }
        self.assertIn("system_id IN ('system-a')", self._allow(system_ids="system-a", **args))
        self.collector.assert_called_with(self.namespace)
        self._deny(system_ids="system-b", **args)
        self._deny(system_ids="system-pending", **args)
        self.scene_scope.assert_not_called()

    def test_link_operation_log_respects_the_stored_system_selection(self):
        uid = self._link(table_id=self.log_rt, table_type="EventLog")
        self._grant(ActionEnum.CREATE_STRATEGY, "scene", self.scene.scene_id)
        self._grant(ActionEnum.VIEW_LINK_TABLE, "link_table", uid)
        args = {"link_table_uid": uid, "link_table_version": 1, "table_id": self.log_rt, "table_type": "EventLog"}
        self._create_system("system-a")
        self._create_system("system-b")
        self.scope_systems.return_value = ["system-a", "system-b"]
        self.assertIn("system_id IN ('system-a')", self._allow(**args))
        self._deny(system_ids="system-b", **args)

    def test_preview_input_and_limit_boundaries(self):
        self._grant(ActionEnum.CREATE_STRATEGY, "scene", self.scene.scene_id)
        self._deny(400, preview_context=None)
        self._deny(400, binding_type=None)
        self._deny(400, scene_id=None)
        self._deny(400, table_id="invalid table")
        self._deny(400, link_table_uid="invalid", link_table_version=1)
        self._deny(400, limit=0)
        self._deny(400, limit=101)
        self._deny(400, headers={"HTTP_X_ASYNC_TASK": "true"})
        self.assertTrue(self._allow(limit=100).endswith("LIMIT 100"))
        self.assertTrue(self._allow(limit=1).endswith("LIMIT 1"))

    def test_rejected_platform_query_does_not_grant_new_project_access(self):
        self._grant(ActionEnum.CREATE_STRATEGY, "scene", self.scene.scene_id)
        self.personal_v3.return_value = True
        self.query.side_effect = APIRequestError("synthetic upstream denied data access")
        response = self._request(table_id=self.personal_rt, table_type="MineBizRt")
        self.assertGreaterEqual(response.status_code, 400)
        self.assertIsNone(response.data["data"])
        self.query.assert_called_once()
        self.project_grant.assert_not_called()

    def test_inconsistent_table_metadata_never_queries_data(self):
        self._grant(ActionEnum.CREATE_STRATEGY, "scene", self.scene.scene_id)
        self.metadata.side_effect = None
        self.metadata.return_value = {"result_table_id": self.other_rt}
        response = self._request()
        self.assertEqual(response.status_code, 403, response.data)
        self.query.assert_not_called()
