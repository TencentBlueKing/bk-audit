# -*- coding: utf-8 -*-
"""
集合入口目标一致性回归测试（HTTP 路由级）

背景：工具候选项与策略枚举是集合入口（无 pk_field），鉴权层若按 query 优先
解析目标，会与资源层（读取 validated_request_data，即请求体）不一致，
攻击者可在 query 传有权限的对象、body 传目标对象实现越权。

本测试覆盖：
1. 目标不一致（query 与 body 不同）时，鉴权使用 body 值，不被 query 污染
2. 合法直用（普通权限）与合法下钻仍能成功
3. 鉴权目标与资源层取数目标同源
"""
from types import SimpleNamespace
from unittest import mock

from apps.permission.handlers.drf import AnyOfPermissions, InstanceActionPermission
from core.exceptions import PermissionException
from services.web.common.caller_permission import CurrentType
from services.web.strategy_v2.views import StrategyViewSet
from services.web.tool.permissions import CallerContextPermission, UseToolPermission
from services.web.tool.views import ToolViewSet
from tests.base import TestCase


def _request(data=None, query_params=None, path_kwargs=None):
    """构造模拟 DRF 请求。

    parser_context.kwargs 模拟路由主键（详情入口才有）；
    集合入口传空，模拟无 pk_field 的路由。
    """
    return SimpleNamespace(
        data=data or {},
        query_params=query_params or {},
        parser_context={"kwargs": path_kwargs or {}},
    )


class TestToolCandidatesTargetConsistency(TestCase):
    """工具输入变量候选项入口：三方目标必须同源"""

    def setUp(self):
        super().setUp()
        self.view = ToolViewSet()
        self.view.action = "input_variable_candidates"
        self.view.kwargs = {}

    def _get_ops(self, request):
        self.view.request = request
        permissions = self.view.get_permissions()
        self.assertEqual(len(permissions), 1)
        self.assertIsInstance(permissions[0], AnyOfPermissions)
        ops = permissions[0].ops
        self.assertEqual(len(ops), 2)
        self.assertIsInstance(ops[0], CallerContextPermission)
        self.assertIsInstance(ops[1], UseToolPermission)
        return ops

    def test_query_uid_does_not_pollute_auth_target(self):
        """query 与 body 不一致时，鉴权必须使用 body 的 uid"""
        request = _request(
            data={"uid": "body-tool", "raw_name": "cc_ids"},
            query_params={"uid": "query-tool"},
        )
        caller_perm, use_perm = self._get_ops(request)

        self.assertEqual(caller_perm.get_instance_id(), "body-tool")
        self.assertEqual(use_perm._get_instance_id(request, self.view), "body-tool")

    def test_auth_target_matches_resource_layer_source(self):
        """鉴权目标与资源层 validated_request_data 同源（均为 body）"""
        request = _request(data={"uid": "body-tool", "raw_name": "cc_ids"})
        caller_perm, use_perm = self._get_ops(request)

        # 资源层读取 validated_request_data["uid"]，来源即请求体
        resource_uid = request.data["uid"]
        self.assertEqual(caller_perm.get_instance_id(), resource_uid)
        self.assertEqual(use_perm._get_instance_id(request, self.view), resource_uid)

    def test_mismatched_target_rejected_before_downstream(self):
        """目标不一致时在下游调用前拒绝：query 传有权限工具、body 传目标工具"""
        # 攻击者携带风险下钻上下文，query 指向有权限的工具，body 指向目标工具
        request = _request(
            data={
                "uid": "target-tool",
                "raw_name": "cc_ids",
                "caller_resource_type": "risk",
                "caller_resource_id": "R1",
            },
            query_params={"uid": "authorized-tool"},
        )
        caller_perm, _ = self._get_ops(request)

        # 关键断言：鉴权目标取 body 的 target-tool，而非 query 的 authorized-tool
        self.assertEqual(caller_perm.get_instance_id(), "target-tool")

        downstream_called = {"n": 0}

        def deny_binding(*args, **kwargs):
            # 模拟 target-tool 与该风险无绑定
            raise PermissionException(action_name="list_risk", permission={}, apply_url="")

        with (
            mock.patch("services.web.risk.permissions.RiskViewPermission.has_risk_permission", return_value=True),
            mock.patch(
                "services.web.common.caller_permission.RiskCallerPermission.extra_context_validate",
                side_effect=deny_binding,
            ),
            mock.patch(
                "services.web.tool.executor.tool.SmartPageSqlTemplateExecutor.execute",
                side_effect=lambda *a, **k: downstream_called.__setitem__("n", 1),
            ),
        ):
            with self.assertRaises(PermissionException):
                caller_perm.has_permission(request, self.view)

        self.assertEqual(downstream_called["n"], 0, "拒绝路径不得触发下游")

    def test_legitimate_direct_use_succeeds(self):
        """合法直用：无 caller 上下文，UseToolPermission 通过"""
        request = _request(data={"uid": "body-tool", "raw_name": "cc_ids"})
        caller_perm, use_perm = self._get_ops(request)

        # 无上下文：CallerContextPermission 返回 False，交回普通权限
        self.assertFalse(caller_perm.has_permission(request, self.view))

        with (
            mock.patch.object(use_perm, "_is_scene_binding_enabled", return_value=True),
            mock.patch.object(use_perm, "_is_resource_manager_exception", return_value=False),
            mock.patch(
                "services.web.common.scope_permission.ScopePermission.check_resource_permission",
                return_value=True,
            ),
            mock.patch("services.web.tool.models.Tool.last_version_tool", return_value=SimpleNamespace()),
        ):
            self.assertTrue(use_perm.has_permission(request, self.view))

    def test_legitimate_drill_succeeds(self):
        """合法下钻：caller 上下文校验通过"""
        request = _request(
            data={
                "uid": "body-tool",
                "raw_name": "cc_ids",
                "caller_resource_type": "risk",
                "caller_resource_id": "R1",
            }
        )
        caller_perm, _ = self._get_ops(request)

        with (
            mock.patch("services.web.risk.permissions.RiskViewPermission.has_risk_permission", return_value=True),
            mock.patch(
                "services.web.common.caller_permission.RiskCallerPermission.extra_context_validate",
                return_value=True,
            ),
        ):
            self.assertTrue(caller_perm.has_permission(request, self.view))


class TestToolEnumTargetConsistency(TestCase):
    """工具枚举入口：三方目标必须同源，且 UseToolPermission 不得抛 AssertionError"""

    def setUp(self):
        super().setUp()
        self.view = ToolViewSet()
        self.view.kwargs = {}

    def _get_ops(self, request, action):
        self.view.action = action
        self.view.request = request
        permissions = self.view.get_permissions()
        self.assertEqual(len(permissions), 1)
        ops = permissions[0].ops
        self.assertEqual(len(ops), 2)
        return ops

    def test_query_related_object_id_does_not_pollute(self):
        """query 与 body 不一致时，鉴权使用 body 的 related_object_id"""
        for action in ("enum_mapping_by_collection", "enum_mapping_by_collection_keys"):
            with self.subTest(action=action):
                request = _request(
                    data={"related_object_id": "body-tool", "collection_id": "c1"},
                    query_params={"related_object_id": "query-tool"},
                )
                caller_perm, use_perm = self._get_ops(request, action)

                self.assertEqual(caller_perm.get_instance_id(), "body-tool")
                # 关键：集合路由无 pk_field，必须显式提供 get_instance_id，
                # 否则会回退到 view.kwargs[lookup_field] 抛 AssertionError
                self.assertEqual(use_perm._get_instance_id(request, self.view), "body-tool")

    def test_use_tool_permission_has_explicit_instance_id(self):
        """集合入口的 UseToolPermission 必须显式传 get_instance_id"""
        request = _request(data={"related_object_id": "body-tool", "collection_id": "c1"})
        _, use_perm = self._get_ops(request, "enum_mapping_by_collection")

        # 不传 get_instance_id 时 view.kwargs 无 uid，会抛 AssertionError
        self.assertTrue(callable(use_perm.get_instance_id))


class TestStrategyEnumTargetConsistency(TestCase):
    """策略枚举入口：普通权限与下钻权限必须与资源层同源"""

    def setUp(self):
        super().setUp()
        self.view = StrategyViewSet()
        self.view.action = "enum_mapping_by_collection"
        self.view.kwargs = {}

    def _get_ops(self, request):
        self.view.request = request
        permissions = self.view.get_permissions()
        self.assertEqual(len(permissions), 1)
        self.assertIsInstance(permissions[0], AnyOfPermissions)
        ops = permissions[0].ops
        self.assertEqual(len(ops), 2)
        self.assertIsInstance(ops[0], CallerContextPermission)
        self.assertIsInstance(ops[1], InstanceActionPermission)
        return ops

    def test_query_does_not_pollute_strategy_target(self):
        """query 传有权限策略、body 传目标策略时，鉴权必须用 body"""
        request = _request(
            data={"related_object_id": "999", "collection_id": "c1"},
            query_params={"related_object_id": "111", "strategy_id": "111"},
        )
        caller_perm, scene_perm = self._get_ops(request)

        self.assertEqual(caller_perm.get_instance_id(), "999")

        # 普通权限反查场景时也必须用 body 的策略主键
        captured = {}

        def fake_filter(**kwargs):
            captured.update(kwargs)
            return mock.Mock(values_list=mock.Mock(return_value=mock.Mock(first=mock.Mock(return_value=1))))

        with mock.patch("services.web.strategy_v2.views.ResourceBindingScene.objects.filter", side_effect=fake_filter):
            scene_perm.get_instance_id()

        self.assertEqual(captured.get("binding__resource_id"), "999")

    def test_auth_target_matches_resource_layer_source(self):
        """鉴权目标与资源层 validated_request_data["related_object_id"] 同源"""
        request = _request(data={"related_object_id": "888", "collection_id": "c1"})
        caller_perm, _ = self._get_ops(request)

        resource_related_object_id = request.data["related_object_id"]
        self.assertEqual(caller_perm.get_instance_id(), resource_related_object_id)

    def test_legitimate_direct_use_uses_body_strategy(self):
        """合法直用：场景反查基于 body 的策略主键"""
        request = _request(data={"related_object_id": "777", "collection_id": "c1"})
        _, scene_perm = self._get_ops(request)

        captured = {}

        def fake_filter(**kwargs):
            captured.update(kwargs)
            return mock.Mock(values_list=mock.Mock(return_value=mock.Mock(first=mock.Mock(return_value=1))))

        with mock.patch("services.web.strategy_v2.views.ResourceBindingScene.objects.filter", side_effect=fake_filter):
            self.assertEqual(scene_perm.get_instance_id(), 1)

        self.assertEqual(captured.get("binding__resource_id"), "777")

    def test_legitimate_drill_succeeds(self):
        """合法下钻：caller 上下文校验通过"""
        request = _request(
            data={
                "related_object_id": "666",
                "collection_id": "c1",
                "caller_resource_type": "risk",
                "caller_resource_id": "R1",
            }
        )
        caller_perm, _ = self._get_ops(request)

        self.assertEqual(caller_perm.current_type, CurrentType.STRATEGY.value)

        with (
            mock.patch("services.web.risk.permissions.RiskViewPermission.has_risk_permission", return_value=True),
            mock.patch(
                "services.web.common.caller_permission.RiskCallerPermission.extra_context_validate",
                return_value=True,
            ),
        ):
            self.assertTrue(caller_perm.has_permission(request, self.view))


class TestDetailRouteStillUsesPathPrimaryKey(TestCase):
    """详情入口（带 pk_field）仍以路由主键为准，不受本次修复影响"""

    def test_execute_prefers_path_uid(self):
        view = ToolViewSet()
        view.action = "execute"
        view.kwargs = {"uid": "path-tool"}
        request = _request(
            data={"uid": "body-tool"},
            query_params={"uid": "query-tool"},
            path_kwargs={"uid": "path-tool"},
        )
        view.request = request

        permissions = view.get_permissions()
        caller_perm = permissions[0].ops[0]

        # bk_resource 会把路由主键注入 request_data 覆盖 body，资源层与 path 同源
        self.assertEqual(caller_perm.get_instance_id(), "path-tool")
