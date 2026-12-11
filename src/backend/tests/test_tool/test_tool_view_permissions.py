# -*- coding: utf-8 -*-
import uuid
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase
from rest_framework.test import APIRequestFactory

from apps.permission.handlers.drf import AnyOfPermissions, InstanceActionPermission
from core.exceptions import PermissionException, ValidationError
from services.web.common.scope_permission import ScopeInstancePermission
from services.web.scene.constants import BindingType, ResourceVisibilityType
from services.web.scene.models import ResourceBinding, ResourceBindingScene, Scene
from services.web.tool.models import Tool
from services.web.tool.permissions import CallerContextPermission, UseToolPermission
from services.web.tool.views import (
    SceneScopeToolViewSet,
    ToolExecuteContactMixin,
    ToolViewSet,
    _append_scene_admin_contact,
)
from tests.base import TestCase


class TestToolViewPermissions(TestCase):
    def setUp(self):
        super().setUp()
        self.factory = APIRequestFactory()
        self.view = ToolViewSet()
        self.view.kwargs = {}

    def _get_use_tool_permission(self, permissions):
        self.assertEqual(len(permissions), 1)
        self.assertIsInstance(permissions[0], AnyOfPermissions)
        permission_ops = permissions[0].ops
        self.assertEqual(len(permission_ops), 2)
        self.assertIsInstance(permission_ops[0], CallerContextPermission)
        self.assertIsInstance(permission_ops[1], UseToolPermission)
        return permission_ops[1]

    def test_execute_permission_uses_uid_kwarg(self):
        request = SimpleNamespace(query_params={}, data={}, parser_context={"kwargs": {"uid": "tool-uid-3"}})
        self.view.request = request
        self.view.action = "execute"
        self.view.kwargs = {"uid": "tool-uid-3"}

        permission = self._get_use_tool_permission(self.view.get_permissions())

        self.assertEqual(permission._get_instance_id(request, self.view), "tool-uid-3")

    def test_execute_permission_prefers_uid_kwarg_over_request_uid(self):
        request = SimpleNamespace(
            query_params={"uid": "query-tool-uid"},
            data={"uid": "data-tool-uid"},
            parser_context={"kwargs": {"uid": "path-tool-uid"}},
        )
        self.view.request = request
        self.view.action = "execute"
        self.view.kwargs = {"uid": "path-tool-uid"}

        permission = self._get_use_tool_permission(self.view.get_permissions())

        self.assertEqual(permission._get_instance_id(request, self.view), "path-tool-uid")

    def test_scene_scope_tool_create_permission_uses_request_scene_id(self):
        view = SceneScopeToolViewSet()
        view.action = "create"
        view.request = SimpleNamespace(method="POST", query_params={}, data={"scene_id": "11"})
        view.kwargs = {}

        permission = view.get_permissions()[0]

        self.assertIsInstance(permission, InstanceActionPermission)
        self.assertEqual(permission._get_instance_id(view.request, view), "11")

    def test_scene_scope_tool_destroy_rejects_conflicting_scene_id(self):
        scene = Scene.objects.create(name="工具归属场景")
        other_scene = Scene.objects.create(name="伪造请求场景")
        tool = Tool.objects.create(
            name="场景工具",
            uid=str(uuid.uuid4()),
            version=1,
            namespace="default",
            tool_type="data_search",
            config={},
            permission_owner="admin",
        )
        binding = ResourceBinding.objects.create(
            resource_type=ResourceVisibilityType.TOOL,
            resource_id=tool.uid,
            binding_type=BindingType.SCENE_BINDING,
        )
        ResourceBindingScene.objects.create(binding=binding, scene_id=scene.scene_id)

        view = SceneScopeToolViewSet()
        view.action = "destroy"
        view.request = SimpleNamespace(
            query_params={},
            data={"scene_id": str(other_scene.scene_id)},
            parser_context={"kwargs": {"uid": tool.uid}},
        )
        view.kwargs = {"uid": tool.uid}

        permission = view.get_permissions()[0]

        self.assertIsInstance(permission, InstanceActionPermission)
        with self.assertRaises(ValidationError):
            permission._get_instance_id(view.request, view)

    def test_use_tool_permission_ignores_square_display_status(self):
        """广场展示关闭（unpublished）的工具，使用权限不校验 published 状态（防回归）"""
        from unittest import mock

        permission = UseToolPermission()
        request = SimpleNamespace(query_params={}, data={}, parser_context={"kwargs": {"uid": "tool-unpublished"}})
        view = ToolViewSet()
        view.kwargs = {"uid": "tool-unpublished"}
        view.request = request

        with (
            mock.patch.object(permission, "_is_scene_binding_enabled", return_value=True),
            mock.patch.object(permission, "_is_resource_manager_exception", return_value=False),
            mock.patch(
                "services.web.common.scope_permission.ScopePermission.check_resource_permission", return_value=True
            ),
            mock.patch("services.web.common.scope_permission.get_request_username", return_value="alice"),
            mock.patch.object(Tool, "last_version_tool", return_value=SimpleNamespace(status="unpublished")),
        ):
            # 广场隐藏的工具仍可由可见性/资源范围决定是否放行，不再因 published 拦截
            self.assertTrue(permission.has_permission(request, view))


class TestUseToolEmptyApplyWindow(SimpleTestCase):
    def _call(self, uid="tool-1"):
        request = SimpleNamespace()
        view = SimpleNamespace(kwargs={"uid": uid}, lookup_field="uid", lookup_url_kwarg=None)
        return UseToolPermission().has_permission(request, view)

    def test_missing_tool_is_plain_message(self):
        with patch.object(Tool, "last_version_tool", return_value=None):
            with self.assertRaises(ValidationError) as raised:
                self._call()

        self.assertEqual(raised.exception.message, "工具不存在，联系场景管理员")
        self.assertEqual(raised.exception.STATUS_CODE, 400)
        self.assertNotEqual(raised.exception.code, "9900403")

    def test_empty_apply_url_keeps_original_message(self):
        denied = PermissionException(action_name="访问资源(tool:tool-1)", permission={}, apply_url="")
        with (
            patch.object(Tool, "last_version_tool", return_value=SimpleNamespace(status="published")),
            patch.object(UseToolPermission, "_is_scene_binding_enabled", return_value=True),
            patch.object(ScopeInstancePermission, "has_permission", side_effect=denied),
        ):
            with self.assertRaises(ValidationError) as raised:
                self._call()

        self.assertEqual(raised.exception.message, "当前用户无 [访问资源(tool:tool-1)] 权限，联系场景管理员")
        self.assertEqual(raised.exception.STATUS_CODE, 400)
        self.assertIsNone(raised.exception.data)
        self.assertNotEqual(raised.exception.code, "9900403")

    def test_inner_apply_url_is_not_returned(self):
        denied = PermissionException(
            action_name="访问资源(tool:tool-1)",
            permission={"id": "tool"},
            apply_url="https://iam.example/apply",
        )
        with (
            patch.object(Tool, "last_version_tool", return_value=SimpleNamespace(status="published")),
            patch.object(UseToolPermission, "_is_scene_binding_enabled", return_value=True),
            patch.object(ScopeInstancePermission, "has_permission", side_effect=denied),
        ):
            with self.assertRaises(ValidationError) as raised:
                self._call()

        self.assertEqual(raised.exception.STATUS_CODE, 400)
        self.assertIsNone(raised.exception.data)
        self.assertEqual(raised.exception.message, "当前用户无 [访问资源(tool:tool-1)] 权限，联系场景管理员")

    def test_disabled_or_deleted_scene_binding_is_400(self):
        with (
            patch.object(Tool, "last_version_tool", return_value=SimpleNamespace(status="published")),
            patch.object(UseToolPermission, "_is_scene_binding_enabled", return_value=False),
        ):
            with self.assertRaises(ValidationError) as raised:
                self._call()

        self.assertEqual(raised.exception.message, "绑定场景停用或被删除，联系场景管理员")
        self.assertEqual(raised.exception.STATUS_CODE, 400)

    def test_execute_contact_does_not_rewrite_these_messages(self):
        self.assertEqual(_append_scene_admin_contact("工具不存在"), "工具不存在，联系场景管理员")
        self.assertEqual(
            _append_scene_admin_contact("当前用户无 [访问资源(tool:tool-1)] 权限，联系场景管理员"),
            "当前用户无 [访问资源(tool:tool-1)] 权限，联系场景管理员",
        )


class TestExecuteContactAppend(SimpleTestCase):
    """执行/调试接口异常统一补充「请联系场景管理员处理」，不区分工具类型、不查库。

    仅两类保持原文案：非 execute/debug action，以及带权限申请链接（apply_url）的 IAM 响应。
    """

    class _Base:
        # mixin.handle_exception 调用 super().handle_exception(exc)，这里返回带 message 的替身响应
        def handle_exception(self, exc):
            return SimpleNamespace(data={"message": str(exc)})

    class _View(ToolExecuteContactMixin, _Base):
        def __init__(self, action="execute", request=None):
            self.action = action
            # 正式执行按 uid，草稿调试只带 tool_type/config/params 而无 uid
            self.request = request or SimpleNamespace(
                data={"uid": "u1"}, query_params={}, parser_context={"kwargs": {}}
            )

    def _result_message(self, action="execute", request=None):
        view = self._View(action=action, request=request)
        return view.handle_exception("查询失败").data["message"]

    def test_execute_appends_contact(self):
        self.assertEqual(self._result_message(), "查询失败，请联系场景管理员处理")

    def test_debug_without_uid_still_appends(self):
        # 草稿调试不传 uid，仅 tool_type/config/params：业务异常仍应补充提示
        debug_request = SimpleNamespace(
            data={"tool_type": "data_search", "config": {}, "params": {}},
            query_params={},
            parser_context={"kwargs": {}},
        )
        self.assertEqual(
            self._result_message(action="tool_execute_debug", request=debug_request),
            "查询失败，请联系场景管理员处理",
        )

    def test_non_execute_action_not_touched(self):
        view = self._View(action="list")
        response = view.handle_exception("查询失败")
        self.assertEqual(response.data["message"], "查询失败")

    def test_apply_url_response_not_touched(self):
        # 已有权限申请链接的 IAM 响应保持原样，不追加提示
        class _IamBase:
            def handle_exception(self, exc):
                return SimpleNamespace(data={"message": "无权限", "apply_url": "http://iam/apply"})

        class _IamView(ToolExecuteContactMixin, _IamBase):
            action = "execute"
            request = SimpleNamespace(data={"uid": "u1"}, query_params={}, parser_context={"kwargs": {}})

        response = _IamView().handle_exception("无权限")
        self.assertEqual(response.data["message"], "无权限")
