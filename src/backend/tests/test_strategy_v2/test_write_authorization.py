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

from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlencode

from bk_resource.base import Resource
from bk_resource.tasks import run_perform_request
from bk_resource.utils.local import local
from blueapps.utils.local import request_local
from django.test import override_settings
from django.urls import resolve
from rest_framework.exceptions import PermissionDenied
from rest_framework.test import APIRequestFactory, force_authenticate

from apps.meta.constants import ConfigLevelChoices
from apps.meta.models import GlobalMetaConfig, ResourceType, System
from apps.notice.models import NoticeGroup
from apps.permission.handlers.actions import ActionEnum
from core.exceptions import PermissionException
from services.web.analyze.constants import ControlTypeChoices
from services.web.analyze.controls.rule_audit import RuleAuditController
from services.web.analyze.models import Control, ControlVersion
from services.web.analyze.storage_node import DorisStorageNode
from services.web.analyze.tasks import call_controller
from services.web.bkbase import flow, flow_operation
from services.web.bkbase.constants import (
    BKBASE_V4_FLOW_CONFIG,
    BKBASE_V4_STORAGE_CLUSTER_MAP,
)
from services.web.databus.constants import (
    COLLECTOR_PLUGIN_ID,
    DEFAULT_REPLICA_WRITE_STORAGE_CONFIG_KEY,
    DORIS_EVENT_PHYSICAL_TABLE_NAME_KEY,
)
from services.web.databus.models import CollectorPlugin
from services.web.risk.constants import EVENT_BASIC_MAP_FIELDS
from services.web.scene.constants import BindingType, ResourceVisibilityType
from services.web.scene.models import ResourceBinding, ResourceBindingScene, Scene
from services.web.strategy_v2.constants import (
    RuleAuditSourceType,
    StrategyStatusChoices,
    StrategyType,
)
from services.web.strategy_v2.models import Strategy, StrategyTag
from services.web.strategy_v2.resources import CreateStrategy
from services.web.strategy_v2.serializers import StrategySerializer
from services.web.vision.models import SceneReportGroup
from tests.base import TestCase
from tests.test_databus.collector.constants import PLUGIN_DATA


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
        self.resource_delay = Resource.delay
        self.delay = self.enterContext(patch.object(Resource, "delay"))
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
        report_group_count = SceneReportGroup.objects.count()
        for method, path in paths:
            with self.subTest(path=path):
                response = self.send(
                    method, path, {"scene_id": self.other_scene.scene_id}, async_task=True, scene_id=self.scene.scene_id
                )
                self.assertEqual(response.status_code, 400, response.data)
                self.assertIn("权限校验目标", str(response.data))
                self.assertIn("scene_id", str(response.data))
        self.assert_no_strategy_side_effects(before)
        self.assertEqual(SceneReportGroup.objects.count(), report_group_count)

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

    def _platform_rule_draft_payload(self, name, rt_id, config_type):
        event_id = {"table": rt_id, "raw_name": "event_id", "display_name": "event_id", "field_type": "string"}
        payload = self.strategy_payload(name, platform=True, draft=True)
        payload["dispatch_rules"][0]["dispatch_mode"] = "direct"
        payload.update(
            strategy_type=StrategyType.RULE.value,
            configs={
                "config_type": config_type,
                "data_source": {"rt_id": rt_id, "source_type": RuleAuditSourceType.REALTIME.value},
                "select": [event_id],
            },
            event_basic_field_configs=[
                {
                    "field_name": field.field_name,
                    "display_name": field.field_name,
                    "is_priority": False,
                    "map_config": {"source_field": "event_id"},
                }
                for field in EVENT_BASIC_MAP_FIELDS
            ],
            rules=[
                {
                    "rule_name": "synthetic rule",
                    "conditions": {"where": {"condition": {"field": event_id, "operator": "eq", "filters": ["old"]}}},
                }
            ],
        )
        return payload

    @override_settings(
        DEFAULT_BK_BIZ_ID=11,
        BKBASE_API_VERSION="v4",
        BKBASE_V4_TENANT="synthetic",
        BKBASE_V4_NAMESPACE="audit",
        BKBASE_V4_STREAM_CLUSTER="stream",
    )
    def test_platform_admin_publishes_and_edits_using_the_collector_log_table(self):
        self.grant(ActionEnum.MANAGE_PLATFORM)
        plugin = CollectorPlugin.objects.create(**{**PLUGIN_DATA, "bkdata_biz_id": 47})
        GlobalMetaConfig.set(
            COLLECTOR_PLUGIN_ID, plugin.collector_plugin_id, ConfigLevelChoices.NAMESPACE, self.namespace
        )
        System.objects.create(system_id="log-system", instance_id="log-system", namespace=self.namespace)
        rt_id = plugin.result_table_id
        default_biz_table = CollectorPlugin.build_result_table_id(11, plugin.collector_plugin_name_en)
        candidates = self.send("get", f"/api/v1/namespaces/{self.namespace}/strategy_table/", table_type="EventLog")
        self.assertEqual(candidates.status_code, 200, candidates.data)
        self.assertEqual(candidates.data, [{"label": plugin.collector_plugin_name, "value": rt_id}])
        self.assertNotEqual(rt_id, default_biz_table)

        payload = self._platform_rule_draft_payload("platform log", rt_id, "EventLog")
        payload["configs"]["data_source"]["system_ids"] = ["log-system"]
        payload["sql"] = f"SELECT event_id FROM {default_biz_table}"
        draft = self.send("post", self.strategy_path, payload)
        self.assertEqual(draft.status_code, 200, draft.data)
        self.controller.assert_not_called()
        strategy_id = draft.data["strategy_id"]
        path = f"{self.strategy_path}{strategy_id}/"
        payload.pop("binding_type")
        payload.pop("sql")
        payload["is_draft"] = False

        input_ref = {"kind": "ResultTable", "tenant": "synthetic", "namespace": "inputs", "name": "collector_log"}
        input_metadata = {
            "kind": "ResultTable",
            "metadata": {**input_ref, "labels": {"result_table_id": rt_id}},
            "spec": {},
            "status": {"phase": "Ok"},
        }
        storage = {"kind": "Doris", "tenant": "synthetic", "namespace": "clusters", "name": "doris"}
        for key, value in {
            BKBASE_V4_FLOW_CONFIG: {"doris_databases": {"doris": "audit_db"}},
            BKBASE_V4_STORAGE_CLUSTER_MAP: {"doris": {"doris": storage}},
            DEFAULT_REPLICA_WRITE_STORAGE_CONFIG_KEY: {"bkbase_cluster_id": "doris"},
            DORIS_EVENT_PHYSICAL_TABLE_NAME_KEY: None,
        }.items():
            GlobalMetaConfig.set(key, value, ConfigLevelChoices.NAMESPACE, self.namespace)

        remote = None

        def accept_flow(*, metadata, spec, **kwargs):
            nonlocal remote
            remote = {"kind": "Flow", "metadata": deepcopy(metadata), "spec": deepcopy(spec), "status": {"phase": "Ok"}}
            return deepcopy(remote)

        def assert_sent_input(spec, filter_value):
            sources = [node for node in spec["nodes"] if node["kind"] == "StreamSourceNode"]
            self.assertEqual([node["data"] for node in sources], [input_ref])
            sql_node = next(node for node in spec["nodes"] if node["kind"] == "StreamNode")
            sql = sql_node["config"]["sql"]
            self.assertEqual(sql_node["inputs"], [sources[0]["name"]])
            self.assertIn(f"FROM {rt_id}", sql)
            self.assertIn(f"'{filter_value}'", sql)
            self.assertNotIn(default_biz_table, sql)
            self.assertEqual(Strategy.objects.get(strategy_id=strategy_id).sql, sql)

        self.controller.side_effect = call_controller.run
        with (
            patch.object(call_controller, "delay", side_effect=call_controller.run),
            patch(
                "services.web.strategy_v2.serializers.ScopePermission.get_system_ids", return_value=[]
            ) as personal_search,
            patch("services.web.strategy_v2.utils.table.bkbase_metadata.get_source_capabilities") as capability,
            patch.object(
                flow.metadata_service, "get_result_tables", return_value=[{"bk_biz_id": 47, "result_table_id": rt_id}]
            ) as metadata,
            patch.object(flow.metadata_service, "get_result_table_ref", return_value=input_ref) as result_ref,
            patch.object(flow.api.bk_base_v4, "result_table_resource_get", return_value=input_metadata),
            patch.object(flow.api.bk_base_v4, "flow_get", side_effect=lambda **kwargs: deepcopy(remote)),
            patch.object(flow, "get_resource_or_none", side_effect=lambda *a, **kw: deepcopy(remote)),
            patch.object(flow.api.bk_base_v4, "flow_create", side_effect=accept_flow) as create,
            patch.object(flow.api.bk_base_v4, "flow_update", side_effect=accept_flow) as update,
            patch.object(flow_operation, "assert_detached"),
            patch.object(RuleAuditController, "storage_nodes", [DorisStorageNode]),
            patch.object(RuleAuditController, "check_flow_status"),
            patch.object(flow, "bk_resource_settings", SimpleNamespace(PLATFORM_AUTH_ACCESS_USERNAME="operator")),
            patch.object(flow, "resource_lock"),
        ):
            from services.web.analyze.constants import FlowDataSourceNodeType
            from services.web.bkbase import table_capabilities

            with patch.object(table_capabilities, "source_node_type", return_value=FlowDataSourceNodeType.REALTIME):
                stale = deepcopy(payload)
                stale["configs"]["data_source"]["rt_id"] = default_biz_table
                refused = self.send("put", path, stale)
                self.assertEqual(refused.status_code, 400, refused.data)
                self.assertIn("操作日志结果表已变化", str(refused.data))

                create.assert_not_called()
                self.controller.assert_not_called()
                self.assertEqual(Strategy.objects.get(strategy_id=strategy_id).status, StrategyStatusChoices.DRAFT)

                published = self.send("put", path, payload)
                self.assertEqual(published.status_code, 200, published.data)
                create.assert_called_once()
                self.assertEqual(result_ref.call_args.args[-1], rt_id)
                assert_sent_input(create.call_args.kwargs["spec"], "old")

                remote["metadata"]["annotations"]["task_stopped"] = "true"
                Strategy.objects.filter(strategy_id=strategy_id).update(status=StrategyStatusChoices.DISABLED)
                payload.pop("is_draft")
                payload["rules"][0]["conditions"]["where"]["condition"]["filters"] = ["edited"]
                edited = self.send("put", path, payload)
                self.assertEqual(edited.status_code, 200, edited.data)
                update.assert_called_once()
                assert_sent_input(update.call_args.kwargs["spec"], "edited")
                self.assertTrue(all(call.args[0] == rt_id for call in capability.call_args_list))
                self.assertTrue(all(call.args[0] == [rt_id] for call in metadata.call_args_list))

                personal_search.assert_not_called()

    @override_settings(BKBASE_API_VERSION="v4")
    def test_platform_admin_can_publish_and_edit_project_table_without_personal_query(self):
        self.grant(ActionEnum.MANAGE_PLATFORM)
        rt_id = "47_project_events"
        payload = self._platform_rule_draft_payload("platform project rule", rt_id, "BizRt")
        draft = self.send("post", self.strategy_path, payload)
        self.assertEqual(draft.status_code, 200, draft.data)
        self.controller.assert_not_called()
        strategy_id = draft.data["strategy_id"]
        path = f"{self.strategy_path}{strategy_id}/"
        payload.pop("binding_type")
        payload["is_draft"] = False
        with (
            patch(
                "services.web.strategy_v2.serializers.bkbase_permissions.get_project_data", return_value=[]
            ) as tables,
            patch.object(StrategySerializer, "_check_user_table_permission", return_value=None) as personal_query,
            patch(
                "services.web.strategy_v2.resources.RuleAuditSourceTypeChecker.rt_support_source_types",
                return_value=[RuleAuditSourceType.REALTIME],
            ),
        ):
            not_in_project = self.send("put", path, payload)
            self.assertEqual(not_in_project.status_code, 400, not_in_project.data)
            self.assertIn("审计项目无权使用全局策略引用的结果表", str(not_in_project.data))
            self.controller.assert_not_called()
            self.assertEqual(Strategy.objects.get(strategy_id=strategy_id).status, StrategyStatusChoices.DRAFT)

            tables.return_value = [{"result_table_id": rt_id}]
            published = self.send("put", path, payload)
            self.assertEqual(published.status_code, 200, published.data)
            self.assertEqual(self.controller.call_args.args[:2], ("create", strategy_id))
            self.assertIn(f"FROM {rt_id}", Strategy.objects.get(strategy_id=strategy_id).sql)

            Strategy.objects.filter(strategy_id=strategy_id).update(status=StrategyStatusChoices.DISABLED)
            payload.pop("is_draft")
            payload["rules"][0]["conditions"]["where"]["condition"]["filters"] = ["edited"]
            edited = self.send("put", path, payload)
            self.assertEqual(edited.status_code, 200, edited.data)
            self.assertEqual(self.controller.call_args.args[:2], ("update", strategy_id))
            self.assertEqual(self.controller.call_count, 2)
            sql = Strategy.objects.get(strategy_id=strategy_id).sql
            self.assertIn(f"FROM {rt_id}", sql)
            self.assertIn("'edited'", sql)
            personal_query.assert_not_called()

    def test_worker_rechecks_platform_permission_for_queued_writes(self):
        self.grant(ActionEnum.MANAGE_PLATFORM)

        def queue(method, path, payload):
            with (
                patch.object(request_local, "request", SimpleNamespace(user=self.user), create=True),
                patch.object(Resource, "delay", self.resource_delay),
                patch.object(run_perform_request, "apply_async", return_value=SimpleNamespace(id="queued")) as enqueue,
            ):
                response = self.send(method, path, payload, async_task=True)
            self.assertEqual(response.data, {"task_id": "queued"})
            task_args = enqueue.call_args.kwargs["args"]
            self.assertEqual(task_args[1], self.user.username)
            return task_args

        draft = self.strategy_payload("worker draft", platform=True, draft=True)
        draft["dispatch_rules"] = []
        task_args = queue("post", self.strategy_path, draft)
        revoked_args = queue("post", self.strategy_path, {**draft, "strategy_name": "second queued draft"})
        with (
            patch("services.web.strategy_v2.permissions.get_local_request", return_value=None),
            patch.object(local, "username", "", create=True),
        ):
            result = run_perform_request.apply(args=task_args, throw=True).get()
            strategy_id = result["strategy_id"]
            self.assertTrue(Strategy.objects.filter(strategy_id=strategy_id, strategy_name="worker draft").exists())
            tag_args = queue(
                "put",
                f"/api/v1/meta/namespaces/{self.namespace}/tags/bindings/",
                {"resource_type": "strategy", "resource_id": str(strategy_id), "tags": ["worker-tag"]},
            )
            run_perform_request.apply(args=tag_args, throw=True).get()
            self.assertTrue(StrategyTag.objects.filter(strategy_id=strategy_id).exists())

            before = Strategy.objects.count()
            self.grants.clear()
            with self.assertRaises(PermissionDenied):
                run_perform_request.apply(args=revoked_args, throw=True)
            self.grant(ActionEnum.MANAGE_PLATFORM)
            with self.assertRaises(PermissionException):
                run_perform_request.apply(args=(revoked_args[0], "", revoked_args[2]), throw=True)
            self.assert_no_strategy_side_effects(before)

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
