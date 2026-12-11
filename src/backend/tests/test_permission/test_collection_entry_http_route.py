# -*- coding: utf-8 -*-
"""
集合入口目标一致性 —— HTTP 路由级回归。

背景：工具输入变量候选项与策略枚举是集合入口（无 pk_field）。鉴权层与资源层
必须解析到同一个目标：鉴权层按 query 优先解析时，会与资源层读取的
validated_request_data（请求体）不一致，造成鉴权对象与取数对象分离。

与 test_collection_entry_target_consistency.py 的分工：
- 该文件用 SimpleNamespace 直接驱动权限对象，验证「权限对象的 getter 读 body」；
- 本文件走真实 HTTP 链路（DRF Request 包装 → bk_resource 主键注入 → 序列化器校验
  → 权限 → 资源层），验证「目标不一致时在下游调用前拒绝，合法直用与合法下钻仍成功」。

验证仅限本地环境：下游 SQL / 枚举查询与 IAM 判定均以 mock 替身隔离，
断言「拒绝路径不触发下游调用」而非真实业务现象。
"""
from types import SimpleNamespace
from unittest import mock

from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import override_settings

from tests.base import TestCase

# blueapps 登录中间件要求 bk_token cookie 与登录缓存一致，测试客户端的 force_login
# 不满足该条件会 302。这里只摘掉这三个中间件，保留 DRF 的 SessionAuthentication，
# 请求仍经过完整的 DRF 认证与权限链路。
_NO_LOGIN_MIDDLEWARE = tuple(
    middleware for middleware in settings.MIDDLEWARE if not middleware.startswith("blueapps.account.middlewares.")
)

_CANDIDATES_URL = "/api/v1/namespaces/default/tool/input_variable_candidates/"
_TOOL_ENUM_URL = "/api/v1/namespaces/default/tool/enum_mapping_by_collection/"
_STRATEGY_ENUM_URL = "/api/v1/namespaces/default/strategy/enum_mapping_by_collection/"

# 鉴权层与资源层必须解析到同一个 body 目标；query 中的值不得参与判定。
# 两个占位目标仅用于区分「请求体声明值」与「查询参数值」，无业务语义。
_TARGET_A = "target-a"
_TARGET_B = "target-b"


class _HttpRouteTestCase(TestCase):
    """真实 HTTP 链路基类：登录用户 + 摘除 blueapps 登录中间件。"""

    def setUp(self):
        super().setUp()
        self.user = get_user_model().objects.create_user(username="route_user")
        self.client.force_login(self.user)

    def _post(self, url, body, query=""):
        with override_settings(MIDDLEWARE=_NO_LOGIN_MIDDLEWARE):
            return self.client.post(f"{url}{query}", data=body, content_type="application/json")

    def _create_smart_page_tool(self, uid):
        """造一个可通过资源层校验的智能页面工具（含候选项数据源）。"""
        from services.web.scene.constants import PanelStatus
        from services.web.tool.constants import ToolTypeEnum
        from services.web.tool.models import Tool

        return Tool.objects.create(
            namespace="default",
            name=f"tool_{uid}",
            uid=uid,
            version=1,
            tool_type=ToolTypeEnum.SMART_PAGE.value,
            permission_owner="admin",
            config={
                "data_sources": [
                    {
                        "name": "ds_main",
                        "data_source_type": "sql_template",
                        "config": {"sql_template": "SELECT 1 AS a"},
                    }
                ],
                "input_variable": [
                    {
                        "raw_name": "cc_ids",
                        "display_name": "业务列表",
                        "required": False,
                        "field_category": "multiselect",
                        "data_source": "ds_main",
                    }
                ],
            },
            status=PanelStatus.PUBLISHED,
        )


class TestToolCandidatesHttpRoute(_HttpRouteTestCase):
    """工具输入变量候选项入口：query 不得参与鉴权目标解析，拒绝时不得触发下游 SQL。"""

    def _patch_downstream(self):
        """下游 SQL 替身：返回可 JSON 序列化的结果，避免渲染阶段递归。"""
        result = SimpleNamespace(result=SimpleNamespace(results=[{"id": 1, "name": "biz"}]))
        return mock.patch(
            "services.web.tool.executor.tool.SmartPageSqlTemplateExecutor.execute",
            return_value=result,
        )

    def test_mismatched_target_rejected_before_downstream(self):
        """query 与 body 目标不一致：按 body 判定并拒绝，且不触发下游 SQL。"""
        body = {
            "uid": _TARGET_B,
            "raw_name": "cc_ids",
            "caller_resource_type": "risk",
            "caller_resource_id": "R1",
        }
        with (
            mock.patch("services.web.risk.permissions.RiskViewPermission.has_risk_permission", return_value=True),
            # 仅 _TARGET_A 存在绑定关系：按 body 判定才会进入拒绝分支
            mock.patch(
                "services.web.common.caller_permission.is_tool_related_to_risk",
                side_effect=lambda risk_id, tool_uid: tool_uid == _TARGET_A,
            ),
            self._patch_downstream() as mocked_execute,
        ):
            resp = self._post(_CANDIDATES_URL, body, f"?uid={_TARGET_A}")

        self.assertEqual(resp.status_code, 400)
        self.assertFalse(mocked_execute.called, "拒绝路径不得触发下游 SQL")

    def test_legitimate_direct_use_succeeds(self):
        """合法直用：无 caller 上下文，普通权限按 body 的 uid 校验并放行。"""
        self._create_smart_page_tool(_TARGET_A)
        body = {"uid": _TARGET_A, "raw_name": "cc_ids"}
        checked = {}

        def _record(resource_type, resource_id, raise_exception=True):
            checked["resource_id"] = resource_id
            return True

        with (
            mock.patch(
                "services.web.common.scope_permission.ScopeInstancePermission._is_scene_binding_enabled",
                return_value=True,
            ),
            mock.patch(
                "services.web.common.scope_permission.ScopeInstancePermission._is_resource_manager_exception",
                return_value=False,
            ),
            mock.patch(
                "services.web.common.scope_permission.ScopePermission.check_resource_permission",
                side_effect=_record,
            ),
            self._patch_downstream() as mocked_execute,
        ):
            resp = self._post(_CANDIDATES_URL, body, f"?uid={_TARGET_B}")

        self.assertEqual(resp.status_code, 200)
        # 关键断言：鉴权用的是 body 的 uid，不是 query 的 uid
        self.assertEqual(checked.get("resource_id"), _TARGET_A)
        self.assertTrue(mocked_execute.called)

    def test_legitimate_drill_succeeds(self):
        """合法下钻：caller 上下文按 body 的 uid 校验通过后放行。"""
        self._create_smart_page_tool(_TARGET_A)
        body = {
            "uid": _TARGET_A,
            "raw_name": "cc_ids",
            "caller_resource_type": "risk",
            "caller_resource_id": "R1",
        }
        checked = {}

        def _record(risk_id, tool_uid):
            checked["tool_uid"] = tool_uid
            return True

        with (
            mock.patch("services.web.risk.permissions.RiskViewPermission.has_risk_permission", return_value=True),
            mock.patch(
                "services.web.common.caller_permission.is_tool_related_to_risk",
                side_effect=_record,
            ),
            self._patch_downstream() as mocked_execute,
        ):
            resp = self._post(_CANDIDATES_URL, body, f"?uid={_TARGET_B}")

        self.assertEqual(resp.status_code, 200)
        # 关键断言：绑定关系校验用的是 body 的 uid，不是 query 的 uid
        self.assertEqual(checked.get("tool_uid"), _TARGET_A)
        self.assertTrue(mocked_execute.called)


class TestToolEnumHttpRoute(_HttpRouteTestCase):
    """工具枚举入口：集合路由无 pk_field，目标由 body 的 related_object_id 指定。"""

    def test_mismatched_target_rejected_before_downstream(self):
        body = {
            "collection_id": "c1",
            "related_object_id": _TARGET_B,
            "caller_resource_type": "risk",
            "caller_resource_id": "R1",
        }
        with (
            mock.patch("services.web.risk.permissions.RiskViewPermission.has_risk_permission", return_value=True),
            mock.patch(
                "services.web.common.caller_permission.is_tool_related_to_risk",
                side_effect=lambda risk_id, tool_uid: tool_uid == _TARGET_A,
            ),
            mock.patch("bk_resource.resource.meta.get_enum_mapping_by_collection") as mocked_enum,
        ):
            resp = self._post(_TOOL_ENUM_URL, body, f"?related_object_id={_TARGET_A}")

        self.assertEqual(resp.status_code, 400)
        self.assertFalse(mocked_enum.called, "拒绝路径不得触发下游枚举查询")

    def test_legitimate_drill_succeeds(self):
        body = {
            "collection_id": "c1",
            "related_object_id": _TARGET_A,
            "caller_resource_type": "risk",
            "caller_resource_id": "R1",
        }
        checked = {}

        def _record(risk_id, tool_uid):
            checked["tool_uid"] = tool_uid
            return True

        with (
            mock.patch("services.web.risk.permissions.RiskViewPermission.has_risk_permission", return_value=True),
            mock.patch("services.web.common.caller_permission.is_tool_related_to_risk", side_effect=_record),
            mock.patch("bk_resource.resource.meta.get_enum_mapping_by_collection", return_value=[]) as mocked_enum,
        ):
            resp = self._post(_TOOL_ENUM_URL, body, f"?related_object_id={_TARGET_B}")

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(checked.get("tool_uid"), _TARGET_A)
        self.assertTrue(mocked_enum.called)


class TestStrategyEnumHttpRoute(_HttpRouteTestCase):
    """策略枚举入口：绑定关系校验与普通权限的场景反查都必须基于 body 的策略主键。"""

    def test_mismatched_target_rejected_before_downstream(self):
        body = {
            "collection_id": "c1",
            "related_object_id": _TARGET_B,
            "caller_resource_type": "risk",
            "caller_resource_id": "R1",
        }
        with (
            mock.patch("services.web.risk.permissions.RiskViewPermission.has_risk_permission", return_value=True),
            mock.patch(
                "services.web.common.caller_permission.is_risk_related_to_strategy",
                side_effect=lambda risk_id, strategy_id: str(strategy_id) == _TARGET_A,
            ),
            mock.patch("bk_resource.resource.meta.get_enum_mapping_by_collection") as mocked_enum,
        ):
            resp = self._post(_STRATEGY_ENUM_URL, body, f"?related_object_id={_TARGET_A}")

        self.assertEqual(resp.status_code, 403)
        self.assertFalse(mocked_enum.called, "拒绝路径不得触发下游枚举查询")

    def test_legitimate_drill_succeeds(self):
        body = {
            "collection_id": "c1",
            "related_object_id": _TARGET_A,
            "caller_resource_type": "risk",
            "caller_resource_id": "R1",
        }
        checked = {}

        def _record(risk_id, strategy_id):
            checked["strategy_id"] = str(strategy_id)
            return True

        with (
            mock.patch("services.web.risk.permissions.RiskViewPermission.has_risk_permission", return_value=True),
            mock.patch("services.web.common.caller_permission.is_risk_related_to_strategy", side_effect=_record),
            mock.patch("bk_resource.resource.meta.get_enum_mapping_by_collection", return_value=[]) as mocked_enum,
        ):
            resp = self._post(_STRATEGY_ENUM_URL, body, f"?related_object_id={_TARGET_B}")

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(checked.get("strategy_id"), _TARGET_A)
        self.assertTrue(mocked_enum.called)

    def test_legitimate_direct_use_resolves_scene_from_body(self):
        """合法直用：场景反查必须用 body 的策略主键，query 不得参与。"""
        body = {"collection_id": "c1", "related_object_id": _TARGET_A}
        captured = {}

        def _fake_filter(**kwargs):
            captured.update(kwargs)
            return mock.Mock(values_list=mock.Mock(return_value=mock.Mock(first=mock.Mock(return_value=None))))

        with (
            mock.patch("services.web.strategy_v2.views.ResourceBindingScene.objects.filter", side_effect=_fake_filter),
            mock.patch("bk_resource.resource.meta.get_enum_mapping_by_collection", return_value=[]),
        ):
            resp = self._post(_STRATEGY_ENUM_URL, body, f"?related_object_id={_TARGET_B}&strategy_id={_TARGET_B}")

        # 场景反查无结果时普通权限拒绝，关键在于反查用的是 body 的策略主键
        self.assertEqual(captured.get("binding__resource_id"), _TARGET_A)
        self.assertNotEqual(resp.status_code, 500)
