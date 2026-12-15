# -*- coding: utf-8 -*-
"""
A-C01 工具执行与风险下钻授权 —— 对抗测试。

覆盖三条越权路径：
1. 外部传入内部信任标志 caller_validated
2. 缺少 current_type / current_object_id 时的兜底放行
3. 鉴权层与执行层读取不同数据源（query 参数 vs 请求体）

验收要求：未授权 / 跨场景 / 绑定不匹配时拒绝请求，且不触发工具执行或下游请求。
"""
from types import SimpleNamespace
from unittest import mock

from core.exceptions import PermissionException
from services.web.common.caller_permission import (
    assert_caller_context_permission,
    extract_caller_context,
    extract_extra_variables,
    should_skip_permission,
    should_skip_permission_from,
)
from services.web.tool.permissions import CallerContextPermission
from tests.base import TestCase


class TestExtractSourceIsolation(TestCase):
    """鉴权层与执行层必须读取同一份数据源：request 源只认请求体。"""

    def test_request_source_ignores_query_params(self):
        # 攻击者把 caller 上下文放 query 参数，请求体不带：鉴权层必须读不到
        request = SimpleNamespace(
            data={"uid": "T1", "params": {}},
            query_params={
                "caller_resource_type": "risk",
                "caller_resource_id": "R_ANY",
                "current_type": "tool",
                "current_object_id": "T1",
            },
        )
        crt, cri = extract_caller_context(request)
        self.assertIsNone(crt)
        self.assertIsNone(cri)

        extras = extract_extra_variables(request)
        self.assertIsNone(extras.get("current_type"))
        self.assertIsNone(extras.get("current_object_id"))

    def test_request_source_reads_body(self):
        # 正常下钻：上下文在请求体中，鉴权层应能读到
        request = SimpleNamespace(
            data={
                "caller_resource_type": "risk",
                "caller_resource_id": "R1",
                "current_type": "tool",
                "current_object_id": "T1",
            },
            query_params={},
        )
        crt, cri = extract_caller_context(request)
        self.assertEqual(crt, "risk")
        self.assertEqual(cri, "R1")
        extras = extract_extra_variables(request)
        self.assertEqual(extras.get("current_type"), "tool")
        self.assertEqual(extras.get("current_object_id"), "T1")

    def test_query_params_cannot_override_body(self):
        # 请求体与 query 同时存在且不一致：query 不得覆盖请求体
        request = SimpleNamespace(
            data={
                "caller_resource_type": "risk",
                "caller_resource_id": "R_BODY",
                "current_object_id": "T_BODY",
            },
            query_params={
                "caller_resource_type": "risk",
                "caller_resource_id": "R_QUERY",
                "current_object_id": "T_QUERY",
            },
        )
        crt, cri = extract_caller_context(request)
        self.assertEqual(cri, "R_BODY")
        extras = extract_extra_variables(request)
        self.assertEqual(extras.get("current_object_id"), "T_BODY")

    def test_caller_validated_not_extractable(self):
        # 内部信任标志不得从任何外部数据源提取
        for source in (
            {"caller_validated": True},
            SimpleNamespace(data={"caller_validated": True}, query_params={"caller_validated": True}),
        ):
            extras = extract_extra_variables(source)
            self.assertNotIn("caller_validated", extras)


class TestRiskCallerPermissionRejectsMissingContext(TestCase):
    """缺少关联对象即拒绝：仅凭 caller 上下文无法确定实际访问目标。"""

    def test_missing_both_context_rejected(self):
        with mock.patch("services.web.risk.permissions.RiskViewPermission.has_risk_permission", return_value=True):
            with self.assertRaises(PermissionException):
                should_skip_permission("risk", "R123", username="u1")

    def test_missing_current_object_id_rejected(self):
        with mock.patch("services.web.risk.permissions.RiskViewPermission.has_risk_permission", return_value=True):
            with self.assertRaises(PermissionException):
                should_skip_permission("risk", "R123", username="u1", current_type="tool")

    def test_missing_current_type_rejected(self):
        with mock.patch("services.web.risk.permissions.RiskViewPermission.has_risk_permission", return_value=True):
            with self.assertRaises(PermissionException):
                should_skip_permission("risk", "R123", username="u1", current_object_id="T1")

    def test_external_caller_validated_cannot_skip_risk_permission(self):
        # 外部传入 caller_validated 不得跳过风险查看权限校验
        with mock.patch(
            "services.web.risk.permissions.RiskViewPermission.has_risk_permission",
            side_effect=PermissionException(action_name="list_risk", permission={}, apply_url=""),
        ) as mocked:
            with self.assertRaises(PermissionException):
                should_skip_permission(
                    "risk",
                    "R123",
                    username="u1",
                    current_type="tool",
                    current_object_id="T1",
                    caller_validated=True,
                )
            self.assertTrue(mocked.called)


class TestCallerContextPermissionBinding(TestCase):
    """CallerContextPermission 必须绑定服务端确定的实例主键。"""

    def _request(self, data=None, query_params=None):
        return SimpleNamespace(data=data or {}, query_params=query_params or {})

    def test_no_caller_context_falls_through(self):
        # 未携带上下文：返回 False，交回 AnyOfPermissions 走原有权限校验
        perm = CallerContextPermission("tool", lambda: "T1")
        self.assertFalse(perm.has_permission(self._request(), None))

    def test_query_only_context_falls_through(self):
        # 上下文只在 query 参数：鉴权层读不到，返回 False
        perm = CallerContextPermission("tool", lambda: "T1")
        request = self._request(
            query_params={"caller_resource_type": "risk", "caller_resource_id": "R_ANY"},
        )
        self.assertFalse(perm.has_permission(request, None))

    def test_missing_instance_id_falls_through(self):
        # 无法确定实际访问目标：不做上下文放行
        perm = CallerContextPermission("tool", lambda: None)
        request = self._request({"caller_resource_type": "risk", "caller_resource_id": "R1"})
        self.assertFalse(perm.has_permission(request, None))

    def test_declared_object_id_is_overridden_by_server_value(self):
        # 请求声明的 current_object_id 被服务端确定的实例主键覆盖
        perm = CallerContextPermission("tool", lambda: "T_SERVER")
        request = self._request(
            {
                "caller_resource_type": "risk",
                "caller_resource_id": "R1",
                "current_type": "strategy",
                "current_object_id": "T_DECLARED",
            }
        )
        with mock.patch("services.web.tool.permissions.should_skip_permission", return_value=True) as mocked:
            self.assertTrue(perm.has_permission(request, None))
            _, kwargs = mocked.call_args
            self.assertEqual(kwargs["current_type"], "tool")
            self.assertEqual(kwargs["current_object_id"], "T_SERVER")

    def test_url_uid_not_matching_declared_object_id_rejected(self):
        # 上下文声明 tool_A，URL 实际为 tool_B：必须拒绝
        perm = CallerContextPermission("tool", lambda: "tool_B")
        request = self._request(
            {
                "caller_resource_type": "risk",
                "caller_resource_id": "R1",
                "current_object_id": "tool_A",
            }
        )
        with mock.patch(
            "services.web.tool.permissions.should_skip_permission",
            side_effect=PermissionException(action_name="list_risk", permission={}, apply_url=""),
        ) as mocked:
            with self.assertRaises(PermissionException):
                perm.has_permission(request, None)
            _, kwargs = mocked.call_args
            # 校验目标必须是 URL 中的 tool_B，而非声明的 tool_A
            self.assertEqual(kwargs["current_object_id"], "tool_B")


class TestResourceLayerSecondCheck(TestCase):
    """资源层二次校验：携带上下文必须通过，未携带不拦截合法直接执行。"""

    def test_no_context_not_blocked(self):
        # 直接执行（无 caller 上下文）：资源层不拦截，由视图层原有权限把关
        assert_caller_context_permission({"uid": "T1", "params": {}}, "u1", "工具:T1")

    def test_context_present_must_pass(self):
        # 携带上下文但校验未通过：拒绝
        data = {
            "caller_resource_type": "risk",
            "caller_resource_id": "R1",
            "current_type": "tool",
            "current_object_id": "T1",
        }
        with mock.patch("services.web.common.caller_permission.should_skip_permission", return_value=False):
            with self.assertRaises(PermissionException):
                assert_caller_context_permission(data, "u1", "工具:T1")

    def test_context_present_and_passed(self):
        data = {
            "caller_resource_type": "risk",
            "caller_resource_id": "R1",
            "current_type": "tool",
            "current_object_id": "T1",
        }
        with mock.patch("services.web.common.caller_permission.should_skip_permission", return_value=True):
            assert_caller_context_permission(data, "u1", "工具:T1")


class TestExecuteToolNoDownstreamOnDenied(TestCase):
    """拒绝时不得触发工具执行或下游请求。"""

    def setUp(self):
        from services.web.scene.constants import PanelStatus
        from services.web.tool.constants import ToolTypeEnum
        from services.web.tool.models import DataSearchToolConfig, Tool

        self.tool = Tool.objects.create(
            namespace="ns",
            name="sec_sql_tool",
            uid="sec_sql_tool_uid",
            version=1,
            tool_type=ToolTypeEnum.DATA_SEARCH.value,
            config={
                "sql": "SELECT 1 as a",
                "referenced_tables": [{"table_name": "t"}],
                "input_variable": [],
                "output_fields": [],
            },
            status=PanelStatus.PUBLISHED,
            updated_by="someone_else",
        )
        DataSearchToolConfig.objects.create(tool=self.tool, data_search_config_type="sql", sql="SELECT 1")

    def test_forged_caller_context_does_not_execute(self):
        # 伪造 caller 上下文（用户无该风险查看权限）：拒绝且不触发执行器
        with (
            mock.patch(
                "services.web.risk.permissions.RiskViewPermission.has_risk_permission",
                side_effect=PermissionException(action_name="list_risk", permission={}, apply_url=""),
            ),
            mock.patch("services.web.tool.executor.tool.ToolExecutorFactory.create_from_tool") as mocked_factory,
        ):
            with self.assertRaises(PermissionException):
                self.resource.tool.execute_tool(
                    {
                        "uid": self.tool.uid,
                        "params": {"tool_variables": []},
                        "caller_resource_type": "risk",
                        "caller_resource_id": "R_NOT_EXIST",
                        "drill_field": "operator",
                        "event_start_time": "2025-08-06 00:00:00",
                        "event_end_time": "2025-08-07 00:00:00",
                    }
                )
            self.assertFalse(mocked_factory.called)

    def test_external_caller_validated_flag_is_ignored(self):
        # 外部传入内部信任标志 caller_validated 不得跳过风险权限校验
        with (
            mock.patch(
                "services.web.risk.permissions.RiskViewPermission.has_risk_permission",
                side_effect=PermissionException(action_name="list_risk", permission={}, apply_url=""),
            ) as mocked_risk,
            mock.patch("services.web.tool.executor.tool.ToolExecutorFactory.create_from_tool") as mocked_factory,
        ):
            with self.assertRaises(PermissionException):
                self.resource.tool.execute_tool(
                    {
                        "uid": self.tool.uid,
                        "params": {"tool_variables": []},
                        "caller_resource_type": "risk",
                        "caller_resource_id": "R_ANY",
                        "caller_validated": True,
                        "current_type": "tool",
                        "current_object_id": self.tool.uid,
                    }
                )
            self.assertTrue(mocked_risk.called)
            self.assertFalse(mocked_factory.called)

    def test_input_variable_candidates_has_second_check(self):
        # 候选项接口必须具备资源层二次校验：伪造上下文不得触发下游 SQL
        with (
            mock.patch(
                "services.web.risk.permissions.RiskViewPermission.has_risk_permission",
                side_effect=PermissionException(action_name="list_risk", permission={}, apply_url=""),
            ),
            mock.patch("services.web.tool.executor.tool.SmartPageSqlTemplateExecutor.execute") as mocked_execute,
        ):
            with self.assertRaises(PermissionException):
                self.resource.tool.get_tool_input_variable_candidates(
                    {
                        "uid": self.tool.uid,
                        "raw_name": "cc_ids",
                        "caller_resource_type": "risk",
                        "caller_resource_id": "R_NOT_EXIST",
                    }
                )
            self.assertFalse(mocked_execute.called)

    def test_enum_mapping_has_second_check(self):
        # 枚举接口必须具备资源层二次校验：伪造上下文不得触发下游查询
        with (
            mock.patch(
                "services.web.risk.permissions.RiskViewPermission.has_risk_permission",
                side_effect=PermissionException(action_name="list_risk", permission={}, apply_url=""),
            ),
            mock.patch("bk_resource.resource.meta.get_enum_mapping_by_collection") as mocked_enum,
        ):
            with self.assertRaises(PermissionException):
                self.resource.tool.get_tool_enum_mapping_by_collection(
                    {
                        "collection_id": "c1",
                        "related_object_id": self.tool.uid,
                        "caller_resource_type": "risk",
                        "caller_resource_id": "R_NOT_EXIST",
                    }
                )
            self.assertFalse(mocked_enum.called)


class TestShouldSkipPermissionFromStillWorks(TestCase):
    """dict 源的正常下钻链路不受影响。"""

    def test_dict_source_full_context(self):
        data = {
            "caller_resource_type": "risk",
            "caller_resource_id": "R1",
            "current_type": "tool",
            "current_object_id": "T1",
        }
        with mock.patch("services.web.risk.permissions.RiskViewPermission.has_risk_permission", return_value=True):
            with mock.patch(
                "services.web.common.caller_permission.RiskCallerPermission.extra_context_validate",
                return_value=True,
            ):
                self.assertTrue(should_skip_permission_from(data, username="u1"))
