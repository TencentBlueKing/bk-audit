# -*- coding: utf-8 -*-
from types import SimpleNamespace
from unittest import mock

from django.test import SimpleTestCase
from iam.eval.constants import KEYWORD_BK_IAM_PATH
from rest_framework.request import Request
from rest_framework.test import APIRequestFactory

from apps.notice.models import NoticeGroup
from apps.notice.resources import GetNoticeCommon
from apps.notice.views import (
    NoticeGroupsViewSet,
    PlatformNotificationTemplateVariablesView,
)
from apps.permission.handlers.actions import ActionEnum
from apps.permission.handlers.drf import InstanceActionPermission
from apps.permission.handlers.resource_types import ResourceEnum
from services.web.scene.constants import ResourceVisibilityType
from services.web.scene.filters import BindingMetadataHelper
from services.web.scene.models import Scene
from tests.base import TestCase


class TestNoticeGroupViewPermissions(TestCase):
    def setUp(self):
        super().setUp()
        self.factory = APIRequestFactory()
        self.view = NoticeGroupsViewSet()

    def test_get_permissions_list_uses_scene_permission(self):
        request = Request(self.factory.get("/notice_group/", {"scene_id": 1}))
        self.view.request = request
        self.view.kwargs = {}
        self.view.action = "list"

        permissions = self.view.get_permissions()

        self.assertEqual(len(permissions), 1)
        self.assertIsInstance(permissions[0], InstanceActionPermission)
        self.assertEqual(permissions[0].actions, [ActionEnum.LIST_NOTICE_GROUP])

    def test_get_scene_id_by_notice_group_supports_path_group_id(self):
        scene = Scene.objects.create(
            name="notice-scene-detail",
            description="scene detail",
        )
        notice_group = NoticeGroup.objects.create(
            group_name="notice-group-detail",
            group_member=["admin"],
            notice_config=[],
        )
        BindingMetadataHelper.create_resource_binding(
            resource_id=str(notice_group.group_id),
            resource_type=ResourceVisibilityType.NOTICE_GROUP,
            scene_id=scene.scene_id,
        )

        request = self.factory.get(f"/notice_group/{notice_group.group_id}/")
        request.parser_context = {"kwargs": {"group_id": str(notice_group.group_id)}}
        self.view.request = request

        self.assertEqual(self.view.get_scene_id_by_notice_group(), scene.scene_id)

    def test_notice_group_batch_create_instance_includes_iam_path(self):
        scene = Scene.objects.create(
            name="notice-scene-batch",
            description="scene batch",
        )
        notice_group = NoticeGroup.objects.create(
            group_name="notice-group-batch",
            group_member=["admin"],
            notice_config=[],
        )
        BindingMetadataHelper.create_resource_binding(
            resource_id=str(notice_group.group_id),
            resource_type=ResourceVisibilityType.NOTICE_GROUP,
            scene_id=scene.scene_id,
        )

        resources = ResourceEnum.NOTICE_GROUP.batch_create_instance([notice_group.group_id])

        self.assertEqual(resources[0][0].attribute[KEYWORD_BK_IAM_PATH], f"/scene,{scene.scene_id}/")


class TestPlatformNotificationTemplateVariablesPermissions(SimpleTestCase):
    def test_normalized_risk_id_is_shared_between_permission_and_resource(self):
        from services.web.risk.permissions import RiskViewPermission

        risk = SimpleNamespace(risk_id="risk-1", strategy_id=1, scene_id=10)
        view = PlatformNotificationTemplateVariablesView()
        view.request = Request(
            APIRequestFactory().get("/", {"strategy_id": "1", "scene_id": "10", "risk_id": " risk-1 "})
        )

        def fake_filter(**kwargs):
            self.assertEqual(kwargs.get("risk_id"), "risk-1")
            return SimpleNamespace(first=lambda: risk)

        with mock.patch("services.web.risk.models.Risk.objects.filter", side_effect=fake_filter):
            permissions = view.get_permissions()
        risk_permissions = [item for item in permissions if isinstance(item, RiskViewPermission)]
        self.assertEqual(len(risk_permissions), 1)
        self.assertEqual(risk_permissions[0].get_instance_id(), "risk-1")

        with mock.patch("apps.notice.views.AnyOfPermissions.has_permission", return_value=True), mock.patch(
            "services.web.risk.permissions.RiskViewPermission.has_permission", return_value=False
        ):
            self.assertFalse(all(item.has_permission(view.request, view) for item in permissions))
        self.assertEqual(view._resolved_template_params["risk_id"], "risk-1")
        self.assertEqual(view._resolved_template_params["scene_id"], "10")
        self.assertIs(view._resolved_template_risk, risk)


class TestListAllNoticeGroup(TestCase):
    def setUp(self):
        super().setUp()
        self.scene_1 = Scene.objects.create(
            name="notice-scene-1",
            description="scene 1",
        )
        self.scene_2 = Scene.objects.create(
            name="notice-scene-2",
            description="scene 2",
        )

    def test_list_all_notice_group_only_returns_target_scene_groups(self):
        notice_group_1 = NoticeGroup.objects.create(
            group_name="notice-group-scene-1",
            group_member=["admin"],
            notice_config=[],
        )
        notice_group_2 = NoticeGroup.objects.create(
            group_name="notice-group-scene-2",
            group_member=["admin"],
            notice_config=[],
        )
        NoticeGroup.objects.create(
            group_name="notice-group-unbound",
            group_member=["admin"],
            notice_config=[],
        )

        BindingMetadataHelper.create_resource_binding(
            resource_id=str(notice_group_1.group_id),
            resource_type=ResourceVisibilityType.NOTICE_GROUP,
            scene_id=self.scene_1.scene_id,
        )
        BindingMetadataHelper.create_resource_binding(
            resource_id=str(notice_group_2.group_id),
            resource_type=ResourceVisibilityType.NOTICE_GROUP,
            scene_id=self.scene_2.scene_id,
        )

        result = self.resource.notice.list_all_notice_group.request({"scene_id": self.scene_1.scene_id})
        group_ids = [item["id"] for item in result]

        self.assertIn(notice_group_1.group_id, group_ids)
        self.assertNotIn(notice_group_2.group_id, group_ids)

    def test_list_all_notice_group_exclude_email_only(self):
        normal = NoticeGroup.objects.create(
            group_name="notice-group-normal",
            group_member=[{"type": "user", "value": "admin"}],
            notice_config=[{"msg_type": "mail"}],
        )
        email_only = NoticeGroup.objects.create(
            group_name="notice-group-email-only",
            group_member=[{"type": "email", "value": "a@example.com"}],
            notice_config=[{"msg_type": "mail"}],
        )
        BindingMetadataHelper.create_resource_binding(
            resource_id=str(normal.group_id),
            resource_type=ResourceVisibilityType.NOTICE_GROUP,
            scene_id=self.scene_1.scene_id,
        )
        BindingMetadataHelper.create_resource_binding(
            resource_id=str(email_only.group_id),
            resource_type=ResourceVisibilityType.NOTICE_GROUP,
            scene_id=self.scene_1.scene_id,
        )

        # 不传 / false：全部返回（时限升级等纯通知场景可选纯邮箱组）
        all_ids = [
            item["id"]
            for item in self.resource.notice.list_all_notice_group.request({"scene_id": self.scene_1.scene_id})
        ]
        self.assertIn(normal.group_id, all_ids)
        self.assertIn(email_only.group_id, all_ids)

        # true：隔绝掉纯邮箱组（处理人/关注人/确认人选组）
        filtered_ids = [
            item["id"]
            for item in self.resource.notice.list_all_notice_group.request(
                {"scene_id": self.scene_1.scene_id, "exclude_email_only": True}
            )
        ]
        self.assertIn(normal.group_id, filtered_ids)
        self.assertNotIn(email_only.group_id, filtered_ids)


class TestListReferencedStrategies(TestCase):
    """通知组列表「引用策略」下拉候选：场景过滤 + 引用了通知组的策略集合"""

    def setUp(self):
        super().setUp()
        self.scene_1 = Scene.objects.create(name="ref-scene-1", description="scene 1")
        self.scene_2 = Scene.objects.create(name="ref-scene-2", description="scene 2")

    def _bind_strategy(self, strategy, scene_id):
        BindingMetadataHelper.create_resource_binding(
            resource_id=str(strategy.strategy_id),
            resource_type=ResourceVisibilityType.STRATEGY,
            scene_id=scene_id,
        )

    def test_scene_only_returns_strategies_referencing_notice_groups(self):
        from services.web.strategy_v2.models import Strategy

        # 场景 1 内的三个策略：分别通过 notice_groups / processor_groups / 无引用 建立
        referenced_by_notice = Strategy.objects.create(
            namespace="default",
            strategy_name="ref-notice-groups",
            notice_groups=[1],
        )
        referenced_by_processor = Strategy.objects.create(
            namespace="default",
            strategy_name="ref-processor-groups",
            processor_groups=[2],
        )
        unreferenced = Strategy.objects.create(
            namespace="default",
            strategy_name="no-group-ref",
        )
        # 场景 2 的策略（也引用了通知组），本场景候选应排除
        other_scene_ref = Strategy.objects.create(
            namespace="default",
            strategy_name="other-scene-ref",
            notice_groups=[9],
        )
        for strategy in (referenced_by_notice, referenced_by_processor, unreferenced):
            self._bind_strategy(strategy, self.scene_1.scene_id)
        self._bind_strategy(other_scene_ref, self.scene_2.scene_id)

        result = self.resource.notice.list_referenced_strategies.request({"scene_id": self.scene_1.scene_id})
        ids = [item["id"] for item in result]

        self.assertIn(referenced_by_notice.strategy_id, ids)
        self.assertIn(referenced_by_processor.strategy_id, ids)
        self.assertNotIn(unreferenced.strategy_id, ids)
        self.assertNotIn(other_scene_ref.strategy_id, ids)
        # 名称回传，供下拉展示
        names = {item["id"]: item["name"] for item in result}
        self.assertEqual(names[referenced_by_notice.strategy_id], "ref-notice-groups")
        self.assertEqual(names[referenced_by_processor.strategy_id], "ref-processor-groups")

    def test_strategy_rule_and_dispatch_rule_references_are_detected(self):
        from services.web.strategy_v2.models import DispatchRule, Strategy, StrategyRule

        strategy = Strategy.objects.create(namespace="default", strategy_name="ref-via-rules")
        self._bind_strategy(strategy, self.scene_1.scene_id)
        # 通知组仅出现在 StrategyRule.processor 中；策略主字段 notice_groups 保持空
        StrategyRule.objects.create(
            strategy=strategy,
            rule_name="rule-with-processor",
            processor=[11],
        )
        DispatchRule.objects.create(
            strategy=strategy,
            rule_name="dispatch-with-confirmer",
            target_scene_id=self.scene_1.scene_id,
            confirmer=[12],
        )

        result = self.resource.notice.list_referenced_strategies.request({"scene_id": self.scene_1.scene_id})
        ids = [item["id"] for item in result]

        self.assertIn(strategy.strategy_id, ids)

    def test_scene_without_bound_strategy_returns_empty(self):
        from services.web.strategy_v2.models import Strategy

        Strategy.objects.create(namespace="default", strategy_name="unbound-ref", notice_groups=[1])

        result = self.resource.notice.list_referenced_strategies.request({"scene_id": self.scene_1.scene_id})

        self.assertEqual(result, [])


class TestGetNoticeCommon(SimpleTestCase):
    def test_returns_member_role_options(self):
        result = GetNoticeCommon().request()

        self.assertEqual(
            result,
            {
                "member_role": [
                    {"value": "责任人", "label": "责任人"},
                    {"value": "责任人上级", "label": "责任人上级"},
                    {"value": "场景管理员", "label": "场景管理员"},
                    {"value": "场景使用者", "label": "场景使用者"},
                    {"value": "系统管理员", "label": "系统管理员"},
                ],
            },
        )
