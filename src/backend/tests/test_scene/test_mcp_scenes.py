# -*- coding: utf-8 -*-
"""审计场景 MCP 的权限、统计口径及批量查询契约。"""

import json
from datetime import timedelta
from unittest import mock

from bk_resource.exceptions import ValidateException
from django.test import override_settings
from django.urls import resolve
from django.utils import timezone

from apps.meta.constants import SystemAuditStatusEnum
from apps.meta.models import System
from apps.permission.handlers.actions import ActionEnum
from core.mcp.base import reject_body_namespace
from services.web.risk.constants import RiskDisplayStatus
from services.web.risk.models import Risk
from services.web.scene.constants import (
    BindingType,
    ResourceVisibilityType,
    SceneStatus,
)
from services.web.scene.exceptions import (
    MCPSceneNotAccessible,
    MCPSceneResponseTooLarge,
)
from services.web.scene.mcp_tools.permissions import PermissionService, ScopePermission
from services.web.scene.mcp_views import MCPUserSceneViewSet
from services.web.scene.models import (
    ResourceBinding,
    ResourceBindingScene,
    Scene,
    SceneDataTable,
    SceneSystem,
)
from services.web.scene.resources_mcp import MCPGetAuditSceneDetails, MCPListAuditScenes
from services.web.scene.serializers import SceneDetailSerializer
from services.web.strategy_v2.constants import StrategySource
from services.web.strategy_v2.models import Strategy
from tests.base import TestCase


class TestSceneMCP(TestCase):
    def setUp(self):
        super().setUp()
        self.scene = Scene.objects.create(name="MCP 主机", description="资产变更", managers=["owner"], users=["reader"])
        self.other = Scene.objects.create(name="MCP 登录", managers=["tester"], users=["tester"])
        self.disabled = Scene.objects.create(name="MCP 停用", status=SceneStatus.DISABLED)
        self.admin = self.enterContext(
            mock.patch.object(PermissionService, "has_action_any_permission", return_value=False)
        )
        self.ids = self.enterContext(mock.patch.object(ScopePermission, "get_scene_ids"))
        self.enterContext(mock.patch("services.web.scene.resources_mcp.get_request_username", return_value="tester"))
        self.authorize([], [self.scene.pk])

    def authorize(self, managed, viewed):
        self.ids.side_effect = lambda scope, action: managed if action == ActionEnum.MANAGE_SCENE else viewed

    def test_routes(self):
        for route in MCPUserSceneViewSet.resource_routes:
            match = resolve(f"/api/v1/mcp_user/meta/{route.endpoint}/")
            self.assertIs(match.func.cls, MCPUserSceneViewSet)
            self.assertEqual(route.method, "POST")
            self.assertIn(reject_body_namespace, route.decorators)

    def test_iam_roles_and_zero_risk_scenes(self):
        pk = self.scene.pk
        for managed, viewed, expected in [
            ([pk], [], ["manager"]),
            ([], [pk], ["user"]),
            ([pk], [pk], ["manager", "user"]),
        ]:
            with self.subTest(roles=expected):
                self.authorize(managed + [self.disabled.pk], viewed)
                data = MCPListAuditScenes().request()
                self.assertEqual(data["total"], 1)
                self.assertEqual(data["scenes"][0]["scene_id"], pk)
                self.assertEqual(data["scenes"][0]["my_roles"], expected)
                self.assertEqual(data["scenes"][0]["active_risk_count"], 0)
                self.assertNotIn("users", data["scenes"][0])
        self.authorize([], [])
        self.assertEqual(
            MCPListAuditScenes().request(), {"scenes": [], "total": 0, "page": 1, "page_size": 20, "has_more": False}
        )

    def test_platform_admin_and_paging(self):
        self.admin.return_value = True
        data = MCPListAuditScenes().request(keyword="MCP ", page_size=1)
        self.admin.assert_called_with(ActionEnum.MANAGE_PLATFORM)
        self.ids.assert_not_called()
        self.assertEqual(data["total"], 2)
        self.assertTrue(data["has_more"])
        self.assertEqual(data["scenes"][0]["my_roles"], ["platform_admin"])
        self.assertEqual(data["scenes"][0]["scene_id"], self.other.pk)
        self.assertEqual(MCPListAuditScenes().request(keyword="变更")["scenes"][0]["scene_id"], self.scene.pk)

    def test_inaccessible_or_missing_scene(self):
        for pk in (self.other.pk, self.disabled.pk, self.disabled.pk + 1000):
            with self.subTest(pk=pk), self.assertRaises(MCPSceneNotAccessible) as error:
                MCPGetAuditSceneDetails().request(scene_ids=[pk])
            self.assertEqual(error.exception.STATUS_CODE, 404)
            self.assertEqual(str(error.exception.code), "2927003")

    def test_mixed_batch_and_all_systems(self):
        SceneSystem.objects.create(scene=self.scene, is_all_systems=True, system_id="")
        SceneDataTable.objects.create(scene=self.scene, table_id="table-a")
        data = MCPGetAuditSceneDetails().request(
            scene_ids=[self.other.pk, self.scene.pk, self.disabled.pk, self.scene.pk]
        )
        self.assertEqual(data["requested_count"], 3)
        self.assertEqual(data["returned_count"], 1)
        self.assertEqual(data["missing_or_unauthorized_scene_ids"], [self.other.pk, self.disabled.pk])
        item = data["items"][0]
        self.assertEqual(item["systems"], [])
        self.assertIn("mcp_list_audit_systems", item["systems_hint"])
        self.assertEqual(item["tables"], [{"table_id": "table-a"}])
        self.assertEqual(item["managers"], ["owner"])
        self.assertEqual(item["user_count"], 1)
        self.assertIsNone(item["users"])
        self.assertNotIn("iam_manager_group_id", item)
        item = MCPGetAuditSceneDetails().request(
            scene_ids=[self.scene.pk],
            include_members=True,
            include_systems=False,
            include_tables=False,
            include_strategies=False,
        )["items"][0]
        self.assertEqual(item["users"], ["reader"])
        for key in ("systems", "tables", "strategies"):
            self.assertIsNone(item[key])

    def test_system_and_strategy_details_match_product(self):
        system = System.objects.create(
            namespace=self.namespace, system_id="mcp-test", name="资产", audit_status=SystemAuditStatusEnum.ACCESSED
        )
        SceneSystem.objects.create(scene=self.scene, system_id=system.system_id)
        for name, source in (("内置", StrategySource.SYSTEM), ("已删", StrategySource.USER), ("有效", StrategySource.USER)):
            strategy = Strategy.objects.create(
                namespace=self.namespace, strategy_name=name, source=source, is_deleted=name == "已删"
            )
            binding = ResourceBinding.objects.create(
                resource_type=ResourceVisibilityType.STRATEGY,
                resource_id=str(strategy.pk),
                binding_type=BindingType.SCENE_BINDING,
            )
            ResourceBindingScene.objects.create(binding=binding, scene=self.scene)
        for days, status in ((1, RiskDisplayStatus.NEW), (400, RiskDisplayStatus.NEW), (2, RiskDisplayStatus.CLOSED)):
            time = timezone.now() - timedelta(days=days)
            Risk.objects.create(
                raw_event_id=f"mcp-scene-{days}",
                strategy=strategy,
                event_time=time,
                event_end_time=time,
                display_status=status,
            )
        item = MCPGetAuditSceneDetails().request(scene_ids=[self.scene.pk])["items"][0]
        self.assertEqual(
            item["systems"],
            [{"system_id": system.system_id, "system_name": system.name, "audit_status": system.audit_status}],
        )
        self.assertEqual(item["strategies"], [{"strategy_id": strategy.pk, "strategy_name": strategy.strategy_name}])
        self.assertEqual(item["active_risk_count"], 1)
        self.assertEqual(item["active_risk_count"], SceneDetailSerializer(self.scene).data["risk_count"])

    def test_request_contract(self):
        for key in ("namespace", "scroll", "storage_cluster_id", "index_set_id"):
            with self.subTest(key=key), self.assertRaises(ValidateException):
                MCPListAuditScenes().request({key: "injected"})
        for ids in ([], [0], [True], ["1"], None):
            with self.subTest(ids=ids), self.assertRaises(ValidateException):
                MCPGetAuditSceneDetails().request(scene_ids=ids)

    @override_settings(MCP_SCENE_MAX_PAGE_SIZE=1, MCP_SCENE_MAX_BATCH_SIZE=1)
    def test_limits(self):
        with self.assertRaises(ValidateException):
            MCPListAuditScenes().request(page_size=2)
        with self.assertRaises(ValidateException):
            MCPGetAuditSceneDetails().request(scene_ids=[self.scene.pk, self.other.pk])
        with override_settings(MCP_SCENE_MAX_PAGE_SIZE=0, MCP_SCENE_MAX_BATCH_SIZE=0):
            self.assertEqual(MCPListAuditScenes().request(page_size=2)["total"], 1)
            self.assertEqual(
                MCPGetAuditSceneDetails().request(scene_ids=[self.scene.pk, self.other.pk])["returned_count"], 1
            )

    def test_response_budget_in_utf8(self):
        data = MCPListAuditScenes().request()
        chars = len(json.dumps(data, ensure_ascii=False, separators=(",", ":")))
        with override_settings(MCP_MAX_RESPONSE_BYTES=chars), self.assertRaises(MCPSceneResponseTooLarge) as error:
            MCPListAuditScenes().request()
        self.assertEqual(error.exception.STATUS_CODE, 413)
        self.assertEqual(str(error.exception.code), "2927004")
