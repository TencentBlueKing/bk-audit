# -*- coding: utf-8 -*-
from types import SimpleNamespace
from unittest import mock

from django.test import TestCase

from core.exceptions import ValidationError
from services.web.scene.constants import (
    BindingType,
    PanelStatus,
    ResourceVisibilityType,
)
from services.web.scene.models import ResourceBinding, ResourceBindingScene, Scene
from services.web.vision.models import Scenario, SceneReportGroup, VisionPanel


class DummyUser:
    def __init__(self, username):
        self.username = username


class DummyRequest:
    def __init__(self, query_params=None, username="admin", method="GET", data=None):
        self.query_params = query_params or {}
        self.data = data if data is not None else {}
        self.method = method
        self.user = DummyUser(username)


class DummyView:
    # 模拟 MetaViewSet
    __name__ = "MetaViewSet"

    @property
    def __class__(self):
        class _C:
            __name__ = "MetaViewSet"

        return _C


class DummyOtherView:
    # 模拟非 meta 的 view
    @property
    def __class__(self):
        class _C:
            __name__ = "DatasetViewSet"

        return _C


class TestToolVisionPermissionConstants(TestCase):
    def test_meta_extracts_constants_and_calls_skip(self):
        from services.web.vision.views import ToolVisionPermission

        # 构造带 constants[...] 的 query
        query = {
            "share_uid": "76ae...ec7",
            "type": "dashboard",
            "constants[system_id]": "1756457818000",
            "constants[caller_resource_type]": "risk",
            "constants[caller_resource_id]": "20250829165705091109",
            "constants[drill_field]": "raw_event_id",
            "constants[event_start_time]": "2025-08-29 16:56:58",
            "constants[event_end_time]": "2025-08-29 16:56:58",
        }
        req = DummyRequest(query)

        expected = {
            "caller_resource_type": "risk",
            "caller_resource_id": "20250829165705091109",
            "drill_field": "raw_event_id",
            "event_start_time": "2025-08-29 16:56:58",
            "event_end_time": "2025-08-29 16:56:58",
            "current_type": "tool",
            "current_object_id": "tool-uid-1",
            'tool_variables': [{'raw_name': 'system_id', 'value': '1756457818000'}],
        }

        with (
            mock.patch.object(ToolVisionPermission, "get_tool_and_panel_id", return_value=("panel", "tool-uid-1")),
            mock.patch("services.web.vision.views.should_skip_permission_from", return_value=True) as m_should_skip,
        ):
            ok = ToolVisionPermission(True).has_permission(req, DummyView())
        self.assertTrue(ok)
        # 断言以 constants 字典形式调用
        args, kwargs = m_should_skip.call_args
        self.assertEqual(args[0], expected)

    def test_non_meta_does_not_use_constants_branch(self):
        from services.web.tool.constants import ToolTypeEnum
        from services.web.tool.models import Tool
        from services.web.vision.views import ToolVisionPermission

        req = DummyRequest()
        # 准备一个真实的 Tool 供权限逻辑读取 updated_by
        real_tool = Tool.objects.create(
            namespace="ns",
            name="vision_related_tool",
            uid="tool",
            version=1,
            tool_type=ToolTypeEnum.BK_VISION.value,
            config={"uid": "v_panel", "input_variable": []},
            updated_by="u",
        )
        # 非 meta 分支走工具权限与分享权限，这里打桩 get_tool_and_panel_id 与权限校验
        with (
            mock.patch.object(ToolVisionPermission, "get_tool_and_panel_id", return_value=("panel", "tool")),
            mock.patch("services.web.vision.views.UseToolPermission.has_permission", return_value=True),
            mock.patch("services.web.vision.views.check_bkvision_share_permission", return_value=True),
            mock.patch("services.web.vision.views.Tool.last_version_tool", return_value=real_tool),
            mock.patch("services.web.vision.views.should_skip_permission_from") as m_skip,
        ):
            ok = ToolVisionPermission().has_permission(req, DummyOtherView())
            self.assertTrue(ok)
            # 非 meta 不应以 constants 字典形式触发 should_skip_permission_from
            self.assertFalse(m_skip.called)

    def test_non_meta_uses_use_tool_permission_with_tool_uid(self):
        from services.web.tool.constants import ToolTypeEnum
        from services.web.tool.models import Tool
        from services.web.vision.views import ToolVisionPermission

        req = DummyRequest()
        real_tool = Tool.objects.create(
            namespace="ns",
            name="vision_related_tool_2",
            uid="tool-2",
            version=1,
            tool_type=ToolTypeEnum.BK_VISION.value,
            config={"uid": "v_panel", "input_variable": []},
            updated_by="u",
        )

        with (
            mock.patch.object(ToolVisionPermission, "get_tool_and_panel_id", return_value=("panel", "tool-2")),
            mock.patch("services.web.vision.views.UseToolPermission") as m_use_tool_perm,
            mock.patch("services.web.vision.views.check_bkvision_share_permission", return_value=True),
            mock.patch("services.web.vision.views.Tool.last_version_tool", return_value=real_tool),
        ):
            m_use_tool_perm.return_value.has_permission.return_value = True
            ok = ToolVisionPermission().has_permission(req, DummyOtherView())
            self.assertTrue(ok)
            m_use_tool_perm.assert_called_once()
            kwargs = m_use_tool_perm.call_args.kwargs
            self.assertIn("get_instance_id", kwargs)
            self.assertEqual(kwargs["get_instance_id"](), "tool-2")


class TestSceneManageViewSetPermission(TestCase):
    def test_bkvision_instance_viewset_uses_panel_permission_for_non_tool_panel(self):
        from services.web.vision.views import (
            BKVisionInstanceViewSet,
            UsePanelPermission,
        )

        panel = VisionPanel.objects.create(
            id="panel_permission_case",
            name="权限报表",
            scenario=Scenario.DEFAULT,
            status=PanelStatus.PUBLISHED,
        )

        view = BKVisionInstanceViewSet()
        # POST 接口：鉴权层与取数层同源，只读请求体
        view.request = mock.MagicMock(
            method="POST",
            query_params={},
            data={"share_uid": panel.id},
        )

        permissions = view.get_permissions()

        self.assertEqual(len(permissions), 1)
        self.assertIsInstance(permissions[0], UsePanelPermission)

    def test_scene_panel_manage_permissions_uses_instance_action_permission(self):
        from apps.permission.handlers.actions import ActionEnum
        from apps.permission.handlers.drf import InstanceActionPermission
        from apps.permission.handlers.resource_types import ResourceEnum
        from services.web.vision.views import ScenePanelManageViewSet

        view = ScenePanelManageViewSet()
        view.action = "list"
        view.request = SimpleNamespace(query_params={"scene_id": "1"}, data={})
        view.kwargs = {}
        permissions = view.get_permissions()

        self.assertEqual(len(permissions), 1)
        self.assertIsInstance(permissions[0], InstanceActionPermission)
        self.assertEqual(permissions[0].actions, [ActionEnum.MANAGE_SCENE])
        self.assertEqual(permissions[0].resource_meta, ResourceEnum.SCENE)

    def test_scene_group_manage_permissions_uses_instance_action_permission(self):
        from apps.permission.handlers.actions import ActionEnum
        from apps.permission.handlers.drf import InstanceActionPermission
        from apps.permission.handlers.resource_types import ResourceEnum
        from services.web.vision.views import SceneReportGroupManageViewSet

        view = SceneReportGroupManageViewSet()
        view.action = "create"
        view.request = mock.MagicMock(query_params={}, data={"scene_id": "1"})
        view.kwargs = {}
        permissions = view.get_permissions()

        self.assertEqual(len(permissions), 1)
        self.assertIsInstance(permissions[0], InstanceActionPermission)
        self.assertEqual(permissions[0].actions, [ActionEnum.MANAGE_SCENE])
        self.assertEqual(permissions[0].resource_meta, ResourceEnum.SCENE)

    def test_get_scene_id_from_query_params(self):
        from services.web.vision.views import ScenePanelManageViewSet

        view = ScenePanelManageViewSet()
        view.request = mock.MagicMock(method="GET", query_params={"scene_id": "123"}, data={})

        self.assertEqual(view.get_scene_id(), "123")

    def test_scene_group_manage_create_permission_uses_request_scene_id(self):
        from services.web.vision.views import SceneReportGroupManageViewSet

        view = SceneReportGroupManageViewSet()
        view.action = "create"
        view.request = mock.MagicMock(method="POST", query_params={}, data={"scene_id": "456"})
        view.kwargs = {}
        permission = view.get_permissions()[0]

        self.assertEqual(permission._get_instance_id(view.request, view), "456")

    def test_scene_group_manage_destroy_permission_uses_group_scene_id(self):
        from services.web.vision.models import SceneReportGroup
        from services.web.vision.views import SceneReportGroupManageViewSet

        scene = Scene.objects.create(name="分组归属场景")
        group = SceneReportGroup.objects.create(scene=scene, name="待删分组")

        view = SceneReportGroupManageViewSet()
        view.action = "destroy"
        view.request = mock.MagicMock(query_params={}, data={})
        view.kwargs = {"group_id": str(group.id)}
        permission = view.get_permissions()[0]

        self.assertEqual(permission._get_instance_id(view.request, view), str(scene.scene_id))

    def test_scene_group_manage_destroy_rejects_conflicting_scene_id(self):
        from services.web.vision.views import SceneReportGroupManageViewSet

        scene = Scene.objects.create(name="真实归属场景")
        other_scene = Scene.objects.create(name="伪造请求场景")
        group = SceneReportGroup.objects.create(scene=scene, name="待更新分组")

        view = SceneReportGroupManageViewSet()
        view.action = "destroy"
        view.request = mock.MagicMock(query_params={}, data={"scene_id": str(other_scene.scene_id)})
        view.kwargs = {"group_id": str(group.id)}
        permission = view.get_permissions()[0]

        with self.assertRaises(ValidationError):
            permission._get_instance_id(view.request, view)

    def test_scene_panel_manage_update_rejects_conflicting_scene_id(self):
        from services.web.vision.views import ScenePanelManageViewSet

        scene = Scene.objects.create(name="报表归属场景")
        other_scene = Scene.objects.create(name="伪造请求场景")
        panel = VisionPanel.objects.create(id="scene-panel-1", name="场景报表")
        binding = ResourceBinding.objects.create(
            resource_type=ResourceVisibilityType.PANEL,
            resource_id=str(panel.id),
            binding_type=BindingType.SCENE_BINDING,
        )
        ResourceBindingScene.objects.create(binding=binding, scene_id=scene.scene_id)

        view = ScenePanelManageViewSet()
        view.action = "update"
        view.request = SimpleNamespace(
            query_params={},
            data={"scene_id": str(other_scene.scene_id)},
            parser_context={"kwargs": {"panel_id": str(panel.id)}},
        )
        view.kwargs = {"panel_id": str(panel.id)}
        permission = view.get_permissions()[0]

        with self.assertRaises(ValidationError):
            permission._get_instance_id(view.request, view)

    def test_scene_panel_manage_create_permission_uses_request_scene_id(self):
        from services.web.vision.views import ScenePanelManageViewSet

        view = ScenePanelManageViewSet()
        view.action = "create"
        view.request = SimpleNamespace(method="POST", query_params={}, data={"scene_id": "789"})
        view.kwargs = {}
        permission = view.get_permissions()[0]

        self.assertEqual(permission._get_instance_id(view.request, view), "789")


class TestShareUidSourceConsistency(TestCase):
    """鉴权层与取数层从同一数据源读取 share_uid"""

    def test_post_rejects_inconsistent_share_uid(self):
        """POST 接口只认请求体：query 与 body 标识不一致时拒绝"""
        from services.web.vision.views import BKVisionInstanceViewSet

        panel_a = VisionPanel.objects.create(
            id="panel_target_a",
            name="报表A",
            scenario=Scenario.DEFAULT,
            status=PanelStatus.PUBLISHED,
        )
        VisionPanel.objects.create(
            id="panel_target_b",
            name="报表B",
            scenario=Scenario.DEFAULT,
            status=PanelStatus.PUBLISHED,
        )

        view = BKVisionInstanceViewSet()
        # 两处标识不一致：无法判断调用方真实目标，直接拒绝
        view.request = mock.MagicMock(
            method="POST",
            query_params={"share_uid": panel_a.id},
            data={"share_uid": "panel_target_b"},
        )

        with self.assertRaises(ValidationError):
            view.get_permissions()

    def test_post_uses_body_share_uid(self):
        """POST 接口从请求体读取 share_uid"""
        from services.web.vision.views import BKVisionInstanceViewSet

        panel = VisionPanel.objects.create(
            id="panel_body_only",
            name="请求体报表",
            scenario=Scenario.DEFAULT,
            status=PanelStatus.PUBLISHED,
        )

        view = BKVisionInstanceViewSet()
        view.request = mock.MagicMock(
            method="POST",
            query_params={},
            data={"share_uid": panel.id},
        )

        self.assertEqual(view.get_instance_id(), panel.id)

    def test_missing_share_uid_rejects(self):
        """query 与 body 都缺失时拒绝请求"""
        from services.web.vision.views import BKVisionInstanceViewSet

        view = BKVisionInstanceViewSet()
        view.request = mock.MagicMock(method="POST", query_params={}, data={})

        with self.assertRaises(ValidationError):
            view.get_permissions()


class TestScenarioPermissionCoverage(TestCase):
    """TOOL / PER_APP 场景的权限校验覆盖"""

    def test_tool_scenario_uses_tool_vision_permission(self):
        from services.web.vision.views import (
            BKVisionInstanceViewSet,
            ToolVisionPermission,
        )

        panel = VisionPanel.objects.create(
            id="panel_tool_scenario",
            name="工具报表",
            scenario=Scenario.TOOL,
            status=PanelStatus.PUBLISHED,
        )

        view = BKVisionInstanceViewSet()
        view.request = mock.MagicMock(
            method="POST",
            query_params={},
            data={"share_uid": panel.id},
        )

        permissions = view.get_permissions()

        self.assertEqual(len(permissions), 1)
        self.assertIsInstance(permissions[0], ToolVisionPermission)

    def test_per_app_scenario_uses_panel_permission(self):
        from services.web.vision.views import (
            BKVisionInstanceViewSet,
            UsePanelPermission,
        )

        panel = VisionPanel.objects.create(
            id="panel_per_app_scenario",
            name="按应用报表",
            scenario=Scenario.PER_APP,
            status=PanelStatus.PUBLISHED,
        )

        view = BKVisionInstanceViewSet()
        view.request = mock.MagicMock(
            method="POST",
            query_params={},
            data={"share_uid": panel.id},
        )

        permissions = view.get_permissions()

        self.assertEqual(len(permissions), 1)
        self.assertIsInstance(permissions[0], UsePanelPermission)


class TestConstantsExtractionByMethod(TestCase):
    """constants 按 method 从对应数据源抽取"""

    def test_post_extracts_constants_from_body_option(self):
        """POST：从 body 的 option.constants 数组抽取，形态为 [{flag, value, uid}]"""
        from services.web.vision.views import ToolVisionPermission

        request = SimpleNamespace(
            method="POST",
            query_params={},
            data={
                "share_uid": "panel_x",
                "option": {
                    "constants": [
                        {"flag": "caller_resource_type", "value": "risk", "uid": None},
                        {"flag": "caller_resource_id", "value": "RISK_1", "uid": None},
                        {"flag": "drill_field", "value": "raw_event_id", "uid": None},
                        {"flag": "event_start_time", "value": "2026-01-01 00:00:00", "uid": None},
                        {"flag": "event_end_time", "value": "2026-01-01 01:00:00", "uid": None},
                        {"flag": "system_id", "value": "bk_audit", "uid": None},
                    ]
                },
            },
        )

        extracted = ToolVisionPermission._extract_constants(request)

        self.assertEqual(extracted["caller_resource_type"], "risk")
        self.assertEqual(extracted["caller_resource_id"], "RISK_1")
        self.assertEqual(extracted["drill_field"], "raw_event_id")
        self.assertEqual(extracted["event_start_time"], "2026-01-01 00:00:00")
        self.assertEqual(extracted["event_end_time"], "2026-01-01 01:00:00")
        self.assertEqual(extracted["tool_variables"], [{"raw_name": "system_id", "value": "bk_audit"}])

    def test_get_extracts_constants_from_query(self):
        """GET：从 query 的 constants[xxx] 平铺键抽取"""
        from services.web.vision.views import ToolVisionPermission

        request = SimpleNamespace(
            method="GET",
            query_params={
                "share_uid": "panel_x",
                "constants[caller_resource_type]": "risk",
                "constants[caller_resource_id]": "RISK_1",
                "constants[system_id]": "bk_audit",
            },
            data={},
        )

        extracted = ToolVisionPermission._extract_constants(request)

        self.assertEqual(extracted["caller_resource_type"], "risk")
        self.assertEqual(extracted["caller_resource_id"], "RISK_1")
        self.assertEqual(extracted["tool_variables"], [{"raw_name": "system_id", "value": "bk_audit"}])

    def test_post_body_constants_not_read_from_query(self):
        """POST：query 中的 constants[...] 不得被读取（与取数层同源）"""
        from services.web.vision.views import ToolVisionPermission

        request = SimpleNamespace(
            method="POST",
            query_params={"constants[caller_resource_type]": "risk"},
            data={"option": {"constants": []}},
        )

        extracted = ToolVisionPermission._extract_constants(request)

        self.assertIsNone(extracted.get("caller_resource_type"))
        self.assertEqual(extracted["tool_variables"], [])
