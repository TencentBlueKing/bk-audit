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

from datetime import timedelta
from unittest import mock

from django.conf import settings
from django.db import connection
from django.db.models import Q
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from pydantic import ValidationError

from apps.meta.models import Tag
from apps.permission.handlers.actions import ActionEnum
from services.web.common.scope_permission import ScopePermission
from services.web.risk.constants import (
    BkSecPushStatus,
    BkSecTicketStatus,
    RiskDisplayStatus,
    RiskViewType,
    bksec_ticket_status_filter,
    resolve_bksec_ticket_status,
)
from services.web.risk.exceptions import RiskEventSceneConflict
from services.web.risk.mcp_tools.exceptions import InvalidRiskQuery, RiskQueryFailed
from services.web.risk.mcp_tools.overview import GetRiskOverviewRequest
from services.web.risk.mcp_tools.search import ListRisksRequest
from services.web.risk.models import Risk, TicketNode, TicketPermission, UserType
from services.web.risk.resources.mcp import MCPGetRiskOverview, MCPListRisks
from services.web.risk.resources.risk import ListEventFieldsByStrategy, ListRisk
from services.web.scene.models import Scene
from services.web.strategy_v2.constants import RiskLevel
from services.web.strategy_v2.models import Strategy, StrategyTag
from tests.base import TestCase


class TestRiskSearch(TestCase):
    def setUp(self):
        super().setUp()
        self.scene = Scene.objects.create(name="查询场景")
        self.strategy = Strategy.objects.create(
            namespace=settings.DEFAULT_NAMESPACE,
            strategy_name="访问异常",
            event_data_field_configs=[
                {"field_name": "port", "display_name": "端口"},
                {"field_name": "secret", "display_name": "内部", "is_show": False},
            ],
        )
        self.now = timezone.now().replace(microsecond=0)
        self.enterContext(mock.patch("services.web.risk.resources.mcp.get_request_username", return_value="tester"))
        self.iam = self.enterContext(mock.patch.object(Risk, "iam_risk_filter", return_value=Q()))
        self.scene_ids = self.enterContext(
            mock.patch.object(ScopePermission, "get_scene_ids", return_value=[self.scene.pk])
        )

    def risk(self, pk, **overrides):
        values = dict(strategy=self.strategy, event_time=self.now, scene_id=self.scene.pk, risk_level="HIGH")
        values.update(overrides)
        return Risk.objects.create(risk_id=pk, raw_event_id=pk, **values)

    def test_deleted_strategy_keeps_risk_but_not_strategy_name(self):
        self.risk("history")
        Strategy._objects.filter(pk=self.strategy.pk).update(is_deleted=True)
        result = MCPListRisks().request(fields=["strategy_name"])
        self.assertEqual(result["items"], [{"risk_id": "history", "strategy_name": None}])
        groups = MCPGetRiskOverview().request()["distributions"]["strategies"]
        self.assertEqual(groups["items"], [{"id": self.strategy.pk, "name": None, "count": 1}])

    def test_view_permissions_and_counts(self):
        self.iam.return_value = Q(pk__in=["visible", "confirm", "outside"])
        self.risk("visible")
        self.risk("outside", scene_id=None)
        self.risk(
            "confirm",
            display_status=RiskDisplayStatus.PENDING_CONFIRM,
            confirmer=["tester"],
            current_operator=["tester"],
            notice_users=["tester"],
        )
        self.risk("local", current_operator=["tester"], notice_users=["tester"])
        self.risk("no-ticket", current_operator=["tester"], notice_users=["tester"])
        self.risk("history")
        for pk in ("confirm", "local"):
            for role in (UserType.OPERATOR, UserType.NOTICE_USER):
                TicketPermission.objects.create(
                    risk_id=pk, user="tester", action=ActionEnum.LIST_RISK.id, user_type=role
                )
        for pk in ("history", "visible", "local"):
            TicketNode.objects.create(
                risk_id=pk, operator="tester", action="RiskExperienceRecord", timestamp=1, is_test=pk == "visible"
            )
        expected = {
            "all": {"visible", "outside", "confirm"},
            "scene": {"visible"},
            "todo": {"local"},
            "watch": {"local"},
            "processed": {"history"},
            "confirm": {"confirm"},
        }
        for view, ids in expected.items():
            with self.subTest(view=view):
                result = MCPListRisks().request(view_type=view, fields=[])
                self.assertEqual(result["total"], len(ids))
                self.assertCountEqual(result["items"], [{"risk_id": pk} for pk in ids])
        self.assertEqual(self.scene_ids.call_args.args[1], ActionEnum.VIEW_SCENE)
        overview = MCPGetRiskOverview().request()
        self.assertEqual(overview["summary"]["view_counts"], {k: len(v) for k, v in expected.items() if k != "scene"})
        self.assertEqual(set(overview["schema_definitions"]["view_type"]), set(RiskViewType.values))
        self.assertEqual(set(overview["schema_definitions"]["status"]), set(RiskDisplayStatus.values))
        self.scene_ids.return_value = []
        self.assertEqual(MCPGetRiskOverview().request(view_type="scene")["summary"]["total_risks"], 0)

    def test_overview_counts_unclassified_snapshots_separately(self):
        self.risk("high")
        self.risk("middle", risk_level="MIDDLE")
        self.risk("low", risk_level="LOW")
        self.risk("unrated", risk_level=None)
        self.risk("unknown", risk_level="unknown")
        summary = MCPGetRiskOverview().request(include_view_counts=False)["summary"]
        self.assertEqual(summary["total_risks"], 5)
        self.assertEqual(summary["by_risk_level"], {"HIGH": 1, "MIDDLE": 1, "LOW": 1})
        self.assertEqual(summary["unclassified_risk_level_count"], 2)
        empty = MCPGetRiskOverview().request(scene_ids=[self.scene.pk + 1])["summary"]
        self.assertEqual(empty["unclassified_risk_level_count"], 0)

    def test_list_uses_snapshot_level_for_historical_risks(self):
        self.strategy.risk_level = "LOW"
        self.strategy.save(update_fields=["risk_level"])
        self.risk("legacy", risk_level="high")
        self.risk("unrated", risk_level=None)
        self.risk("unknown", risk_level="unknown")
        result = MCPListRisks().request(fields=["risk_level", "risk_level_label"])
        self.assertCountEqual(
            result["items"],
            [
                {"risk_id": "legacy", "risk_level": "HIGH", "risk_level_label": str(RiskLevel.HIGH.label)},
                {"risk_id": "unrated", "risk_level": None, "risk_level_label": None},
                {"risk_id": "unknown", "risk_level": None, "risk_level_label": None},
            ],
        )

        summary = MCPGetRiskOverview().request(include_view_counts=False)["summary"]
        self.assertEqual(summary["by_risk_level"], {"HIGH": 1, "MIDDLE": 0, "LOW": 0})
        self.assertEqual(summary["unclassified_risk_level_count"], 2)
        rated = MCPListRisks().request(risk_levels=["HIGH"], fields=["risk_level"])
        self.assertEqual(rated["items"], [{"risk_id": "legacy", "risk_level": "HIGH"}])

    def test_risk_pages_break_ties_without_overriding_explicit_order(self):
        for pk in ("b", "d", "a", "c"):
            self.risk(pk)
        for params, expected in (
            ({}, ["d", "c", "b", "a"]),
            ({"sort": ["-risk_level", "-event_time"]}, ["d", "c", "b", "a"]),
            ({"sort": ["-event_time", "risk_id"]}, ["a", "b", "c", "d"]),
        ):
            with self.subTest(params=params):
                ids = []
                for page in (1, 2):
                    result = MCPListRisks().request(fields=[], page=page, page_size=2, **params)
                    self.assertEqual(result["total"], 4)
                    ids.extend(item["risk_id"] for item in result["items"])
                self.assertEqual(ids, expected)

    def test_ticket_states_and_distributions(self):
        other = Scene.objects.create(name="应用场景")
        states = [
            (BkSecPushStatus.NOT_PUSHED, True, BkSecTicketStatus.NOT_PUSHED),
            (BkSecPushStatus.FAILED, False, BkSecTicketStatus.PUSH_FAILED),
            (BkSecPushStatus.SUCCESS, False, BkSecTicketStatus.PUSHED_OPEN),
            (BkSecPushStatus.SUCCESS, True, BkSecTicketStatus.PUSHED_FINISHED),
            (BkSecPushStatus.SUCCESS, None, BkSecTicketStatus.PUSHED_UNKNOWN),
        ]
        for index, (push, finished, state) in enumerate(states):
            self.risk(
                state.value,
                bksec_push_status=push,
                bksec_ticket_finished=finished,
                scene_id=other.pk if index == 0 else self.scene.pk,
                has_report=index == 1,
            )
            self.assertEqual(resolve_bksec_ticket_status(push, finished), state)
            self.assertEqual(Risk.objects.get(bksec_ticket_status_filter(state)).pk, state.value)
        result = MCPGetRiskOverview().request(top_n=1, include_view_counts=False, include_schema_definitions=False)
        self.assertNotIn("schema_definitions", result)
        summary = result["summary"]
        self.assertNotIn("view_counts", summary)
        self.assertEqual(summary["total_risks"], 5)
        self.assertEqual(summary["has_report_count"], 1)
        self.assertEqual(summary["by_bksec_ticket_status"], dict.fromkeys(BkSecTicketStatus.values, 1))
        self.assertEqual(
            result["distributions"]["scenes"],
            {
                "total": 2,
                "truncated": True,
                "items": [{"id": self.scene.pk, "name": self.scene.name, "count": 4}],
            },
        )
        result = MCPListRisks().request(
            bksec_ticket_statuses=["pushed_unknown", "push_failed"], fields=["bksec_ticket_status"]
        )
        self.assertCountEqual(
            result["items"], [{"risk_id": key, "bksec_ticket_status": key} for key in ("pushed_unknown", "push_failed")]
        )

    def test_full_filter_and_projection(self):
        tag = Tag.objects.create(tag_name="访问")
        StrategyTag.objects.create(strategy=self.strategy, tag=tag)
        self.risk(
            "A",
            title="敏感访问",
            event_content="甲乙丙丁",
            operator=["owner"],
            current_operator=["tester"],
            notice_users=["watcher"],
            event_type=["read"],
            event_data={"port": 80, "secret": "hidden"},
        )
        self.risk("B", title="未命中", event_time=self.now + timedelta(days=1))
        filters = dict(
            scene_ids=[self.scene.pk],
            strategy_ids=[self.strategy.pk],
            tag_ids=[tag.pk],
            risk_ids=["A", "B"],
            statuses=["closed", "new"],
            risk_levels=["HIGH"],
            risk_labels=["normal"],
            has_report=False,
            operators=["unused", "owner"],
            current_operators=["tester"],
            notice_users=["watcher"],
            title="访问",
            event_content="甲乙",
            event_type="read",
            start_time=self.now.isoformat(),
            end_time=(self.now + timedelta(days=1)).isoformat(),
        )
        data = MCPListRisks().request(**filters, event_content_max_length=2, fields=["event_content", "tags"])
        self.assertEqual(
            data,
            {
                "total": 1,
                "page": 1,
                "page_size": 20,
                "returned_fields": ["risk_id", "event_content", "tags", "event_content_truncated"],
                "items": [
                    {
                        "risk_id": "A",
                        "event_content": "甲乙",
                        "event_content_truncated": True,
                        "tags": [{"tag_id": tag.pk, "tag_name": "访问"}],
                    }
                ],
            },
        )
        full = MCPListRisks().request(**filters, event_content_max_length=0, include_event_data=True)
        self.assertEqual(full["items"][0]["event_content"], "甲乙丙丁")
        self.assertFalse(full["items"][0]["event_content_truncated"])
        self.assertEqual(full["items"][0]["event_data"], {"port": 80})
        self.assertEqual(set(full["items"][0]), set(full["returned_fields"]))
        self.assertNotIn("sql", full)

    def test_no_visible_risks_or_strategy_fields(self):
        self.risk("hidden")
        other = Strategy.objects.create(namespace=settings.DEFAULT_NAMESPACE, strategy_name="可查看策略")
        self.risk("allowed", strategy=other)
        self.iam.return_value = Q(pk="allowed")
        with mock.patch.object(ListEventFieldsByStrategy, "list_fields") as fields:
            result = MCPGetRiskOverview().request(
                strategy_ids=[self.strategy.pk], include_event_fields_for_strategy_ids=[self.strategy.pk]
            )
            mixed = MCPGetRiskOverview().request(include_event_fields_for_strategy_ids=[self.strategy.pk])
            fields.assert_not_called()
        self.assertEqual(mixed["summary"]["total_risks"], 1)
        self.assertEqual(mixed["strategy_event_fields"], [])
        self.assertEqual(result["strategy_event_fields"], [])
        self.assertEqual(result["summary"]["total_risks"], 0)
        self.assertEqual(result["summary"]["has_report_count"], 0)
        self.assertIsNone(result["summary"]["earliest_event_time"])
        self.assertIsNone(result["summary"]["latest_event_time"])
        self.assertEqual(result["summary"]["by_status"], dict.fromkeys(RiskDisplayStatus.values, 0))
        for group in ("scenes", "strategies", "tags"):
            self.assertEqual(result["distributions"][group], {"total": 0, "truncated": False, "items": []})
        self.iam.return_value = Q(pk__in=[])
        with mock.patch.object(ListRisk, "retrieve_via_bkbase") as retrieve:
            data = MCPListRisks().request(
                event_filters=[{"field": "operator", "display_name": "责任人", "operator": "=", "value": "tester"}]
            )
            retrieve.assert_not_called()
        self.assertEqual(data["items"], [])
        self.assertEqual(data["total"], 0)

    def test_list_loads_snapshot_only_for_db_event_data(self):
        for pk in ("A", "B"):
            self.risk(pk, event_data={"port": 80}, event_evidence="large")
        filters = [{"field": "port", "display_name": "端口", "operator": "IN", "value": [443]}]
        matches = [
            {"risk_id": pk, "dteventtimestamp": int(self.now.timestamp() * 1000), "__matched_event_data": {"port": 443}}
            for pk in ("A", "B")
        ]
        for fields, event_filters, expected_port in (
            (["risk_id"], [], None),
            (["event_data"], [], 80),
            (["risk_id"], filters, None),
            (["event_data"], filters, 443),
        ):
            with self.subTest(fields=fields, event_filters=event_filters), mock.patch(
                "bk_resource.api.bk_base.query_sync", side_effect=[{"list": [{"count": 2}]}, {"list": matches}]
            ), CaptureQueriesContext(connection) as queries:
                result = MCPListRisks().request(fields=fields, event_filters=event_filters, sort=["risk_id"])
                expected = [{"risk_id": pk} for pk in ("A", "B")]
                if expected_port:
                    for item in expected:
                        item["event_data"] = {"port": expected_port}
                self.assertEqual(result["items"], expected)
                # 统计整次请求的快照读取次数，防止延迟字段在渲染时逐行补查。
                sql = [q["sql"] for q in queries]
                self.assertFalse(any("`risk_risk`.`event_evidence`" in q for q in sql))
                snapshots = [q for q in sql if "`risk_risk`.`event_data`" in q]
                self.assertEqual(len(snapshots), 1 if expected_port == 80 else 0)

    def test_event_page_rejects_missing_or_inaccessible_risks(self):
        self.risk("A")
        self.risk("revoked")
        self.iam.return_value = Q(risk_id="A")
        filters = [{"field": "port", "display_name": "端口", "operator": "=", "value": 80}]
        # 命中时间合法才能通过场景检查，进入原始页和当前权限复核。
        timestamp = int(self.now.timestamp() * 1000)
        for ids in (["missing"], ["A", "missing"], ["A", "revoked"]):
            matches = [{"risk_id": pk, "dteventtimestamp": timestamp} for pk in ids]
            with self.subTest(ids=ids), mock.patch(
                "bk_resource.api.bk_base.query_sync", side_effect=[{"list": [{"count": len(ids)}]}, {"list": matches}]
            ), self.assertRaises(RiskQueryFailed) as error:
                MCPListRisks().request(fields=["risk_id"], event_filters=filters)
            self.assertIsInstance(error.exception.__cause__, RuntimeError)
            self.assertEqual(str(error.exception.__cause__), "关联事件与当前风险可见范围不一致")

    def test_event_page_checks_hit_time_and_scene_before_returning_rows(self):
        risk = self.risk("A")
        filters = [{"field": "port", "display_name": "端口", "operator": "=", "value": 80}]
        hit = {"risk_id": risk.pk, "dteventtimestamp": int(self.now.timestamp() * 1000)}

        def query(row):
            with mock.patch(
                "bk_resource.api.bk_base.query_sync", side_effect=[{"list": [{"count": 1}]}, {"list": [row]}]
            ):
                return MCPListRisks().request(fields=["risk_id"], event_filters=filters)

        with self.assertRaises(RiskQueryFailed) as missing_time:
            query({"risk_id": risk.pk})
        self.assertIsInstance(missing_time.exception.__cause__, RiskEventSceneConflict)

        other = self.risk("B")
        Risk.objects.filter(pk=other.pk).update(raw_event_id=risk.raw_event_id)
        self.assertEqual(query(hit)["items"], [{"risk_id": risk.pk}])
        for scene_id in (Scene.objects.create(name="其他场景").pk, None):
            Risk.objects.filter(pk=other.pk).update(scene_id=scene_id)
            with self.subTest(scene_id=scene_id), self.assertRaises(RiskQueryFailed) as conflict:
                query(hit)
            self.assertIsInstance(conflict.exception.__cause__, RiskEventSceneConflict)

    def test_event_fields_and_bkbase(self):
        self.risk("A")
        overview = MCPGetRiskOverview().request(include_event_fields_for_strategy_ids=[self.strategy.pk])
        self.assertIn("port", [item["field_name"] for item in overview["strategy_event_fields"]])
        self.assertEqual(
            MCPGetRiskOverview().request(include_event_fields_for_strategy_ids=[self.strategy.pk + 1])[
                "strategy_event_fields"
            ],
            [],
        )
        row = Risk.prefetch_strategy_tags(Risk.objects.all()).get(pk="A")
        row.filtered_event_data = {"port": 80, "extra": "ignored"}
        page = mock.Mock()
        page.page.object_list = ["A"]
        page.page.paginator.count = 1
        filters = [{"field": "port", "display_name": "端口", "operator": "IN", "value": [80, 443]}]
        with mock.patch.object(ListRisk, "retrieve_via_bkbase", return_value=([row], page, ["sql"])) as retrieve:
            result = MCPListRisks().request(event_filters=filters, sort=["-event_data.port"])
        self.assertEqual(retrieve.call_args.kwargs["event_filters"], filters)
        self.assertEqual(retrieve.call_args.kwargs["order_fields"], ["-event_data.port"])
        with mock.patch.object(ListRisk, "retrieve_via_bkbase", return_value=([row], page, [])) as retrieve:
            MCPListRisks().request(event_filters=filters)
        self.assertEqual(retrieve.call_args.kwargs["order_fields"], ["-event_time", "-risk_id"])
        self.assertEqual(list(retrieve.call_args.kwargs["base_queryset"].values_list("pk", flat=True)), ["A"])
        self.assertEqual(result["items"][0]["event_data"], {"port": 80})
        self.assertNotIn("sql", result)

    def test_same_name_fields_use_explicit_source_and_project_json_only(self):
        self.strategy.event_data_field_configs.extend(
            [
                {"field_name": "operator", "display_name": "风险人"},
                {"field_name": "event_data.ip", "display_name": "旧配置"},
            ]
        )
        self.strategy.save(update_fields=["event_data_field_configs"])
        self.risk("A", event_data={"operator": "snapshot"})
        ids = [self.strategy.pk]
        overview = MCPGetRiskOverview().request(include_event_fields_for_strategy_ids=ids)
        self.assertCountEqual(
            [
                (f["display_name"], f["type"])
                for f in overview["strategy_event_fields"]
                if f["field_name"] == "operator"
            ],
            [("责任人", "basic_event_field"), ("风险人", "event_data_field")],
        )
        self.assertNotIn("event_data.ip", [f["field_name"] for f in overview["strategy_event_fields"]])
        web = ListEventFieldsByStrategy().perform_request({"strategy_ids": ids})
        self.assertIn("event_data.ip", [f["field_name"] for f in web])
        self.assertEqual([f["display_name"] for f in web if f["field_name"] == "operator"], ["责任人"])

        basic = {"field": "operator", "display_name": "责任人", "operator": "=", "value": "owner"}
        extended = dict(basic, display_name="风险人", type="event_data_field", value="actor")
        secret = {"field": "secret", "display_name": "内部", "operator": "=", "value": "private"}
        hit = {
            "risk_id": "A",
            "dteventtimestamp": int(self.now.timestamp() * 1000),
            "__matched_event_data": {"operator": "actor", "secret": "private", "port": 80},
        }
        with mock.patch(
            "bk_resource.api.bk_base.query_sync", side_effect=[{"list": [{"count": 1}]}, {"list": [hit]}]
        ) as query:
            result = MCPListRisks().request(event_filters=[basic, extended, secret], sort=["-event_data.operator"])
        self.assertEqual(result["items"][0]["event_data"], {"operator": "actor"})
        for call in query.call_args_list:
            sql = call.kwargs["sql"].replace("`", "")
            self.assertIn("matched_event_src.operator = 'owner'", sql)
            self.assertIn("JSON_EXTRACT_STRING(matched_event_src.event_data, '$.operator') = 'actor'", sql)
        self.assertIn("JSON_EXTRACT_STRING(matched_event.event_data, '$.operator')", query.call_args.kwargs["sql"])

    def test_event_field_validation_is_scoped_and_preserves_legal_empty_intersections(self):
        self.risk("A")
        other = Strategy.objects.create(
            namespace=settings.DEFAULT_NAMESPACE, strategy_name="另一策略", event_data_field_configs=[{"field_name": "ip"}]
        )
        self.risk("B", strategy=other)
        port = {"field": "port", "display_name": "端口", "operator": "=", "value": 80}
        ip = dict(port, field="ip", display_name="ip", value="example")
        with mock.patch.object(ListRisk, "retrieve_via_bkbase") as retrieve:
            self.assertEqual(MCPListRisks().request(event_filters=[port, ip])["total"], 0)
            self.iam.return_value = Q(pk="A")
            for condition in (
                ip,
                dict(port, field="unknown"),
                dict(port, display_name="错误"),
                dict(port, field="operator", type="event_data_field"),
            ):
                with self.subTest(condition=condition), self.assertRaises(InvalidRiskQuery):
                    MCPListRisks().request(event_filters=[condition])
            self.iam.return_value = Q(pk__in=[])
            self.assertEqual(MCPListRisks().request(event_filters=[ip])["total"], 0)
            retrieve.assert_not_called()
        self.iam.return_value = Q()
        with mock.patch("bk_resource.api.bk_base.query_sync", return_value={"list": [{"count": 0}]}) as query:
            self.assertEqual(MCPListRisks().request(event_filters=[ip])["total"], 0)
            query.assert_called_once()

    def test_deleted_strategy_has_no_event_fields_to_validate(self):
        self.risk("history")
        Strategy._objects.filter(pk=self.strategy.pk).update(is_deleted=True)
        port = {"field": "port", "display_name": "端口", "operator": "=", "value": 80}
        with mock.patch.object(ListRisk, "retrieve_via_bkbase") as retrieve:
            self.assertEqual(MCPListRisks().request(event_filters=[port])["total"], 0)
            retrieve.assert_not_called()

    def test_explicit_json_time_and_mixed_numeric_sort(self):
        self.strategy.event_data_field_configs = [
            {"field_name": "event_time", "display_name": "原时间"},
            {"field_name": "strategy_id", "display_name": "来源标识"},
        ]
        self.strategy.save(update_fields=["event_data_field_configs"])
        self.risk("A")
        basic = {"field": "strategy_id", "display_name": "命中策略ID", "operator": ">", "value": 1}
        extended = dict(basic, type="event_data_field", display_name="来源标识", operator="=", value="abc")
        timestamp = dict(extended, field="event_time", display_name="原时间", value=123)
        hit = {"risk_id": "A", "dteventtimestamp": int(self.now.timestamp() * 1000)}
        with mock.patch(
            "bk_resource.api.bk_base.query_sync", side_effect=[{"list": [{"count": 1}]}, {"list": [hit]}]
        ) as query:
            MCPListRisks().request(event_filters=[basic, extended, timestamp], sort=["event_data.strategy_id"])
        sql = query.call_args.kwargs["sql"].replace("`", "")
        self.assertIn("CAST(matched_event_src.strategy_id AS DOUBLE)", sql)
        self.assertIn("JSON_EXTRACT_STRING(matched_event_src.event_data, '$.event_time') = 123", sql)
        self.assertIn("JSON_EXTRACT_STRING(matched_event_src.event_data, '$.strategy_id') = 'abc'", sql)
        self.assertIn("JSON_EXTRACT_STRING(matched_event.event_data, '$.strategy_id') AS __order_event_field", sql)

    def test_legacy_basic_field_priority_and_invalid_sources(self):
        condition = {"field": "operator", "display_name": "风险人", "operator": "=", "value": "owner"}
        self.assertEqual(ListRisksRequest(event_filters=[condition]).event_filters[0].type, "basic_event_field")
        for invalid in (
            dict(condition, type="unknown"),
            dict(condition, type="basic_event_field", field="port"),
            dict(condition, type="event_data_field", field="event_data.operator"),
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValidationError):
                ListRisksRequest(event_filters=[invalid])

    def test_event_filters_preserve_text_and_match_only_synced_events(self):
        self.risk("pending", manual_synced=False)
        for op, value, expected in (
            ("=", " ls ", "' ls '"),
            ("CONTAINS", " admin ", "'% admin %'"),
            ("IN", [" admin ", "root "], "IN (' admin ', 'root ')"),
            ("NOT IN", [" admin ", "root "], "IN (' admin ', 'root ')"),
        ):
            filters = [{"field": "port", "display_name": "端口", "operator": op, "value": value}]
            with self.subTest(op=op), mock.patch(
                "bk_resource.api.bk_base.query_sync", return_value={"list": [{"count": 0}]}
            ) as query:
                data = MCPListRisks().request(event_filters=filters, sort=["-event_data.port"])
                self.assertEqual(data["total"], 0)
                self.assertEqual(data["items"], [])
                self.assertIn(expected, query.call_args.kwargs["sql"])
        self.assertEqual(MCPListRisks().request()["total"], 1)

    def test_event_time_list_uses_each_timestamp(self):
        valid = ["2026-08-11 10:00:00", "2026-08-11 10:00:01"]
        condition = {"field": "event_time", "display_name": "事件发生时间", "operator": "IN", "value": valid}
        self.assertEqual(ListRisksRequest(event_filters=[condition]).event_filters[0].value, valid)
        for value in (["2026-08-11 10:00:00", "2026-02-30 00:00:00"], ["2026-08-11T10:00:00"], [1]):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                ListRisksRequest(event_filters=[dict(condition, value=value)])
        with self.assertRaises(ValidationError):
            ListRisksRequest(event_filters=[dict(condition, field="port", value=["a", "  "])])

    @override_settings(MCP_RISK_MAX_PAGE_SIZE=100)
    def test_invalid_options(self):
        for request in (
            {"namespace": "other"},
            {"index_set_id": 1},
            {"storage_cluster_id": 1},
            {"scroll": True},
            {"fields": ["permission"]},
            {"sort": ["strategy__configs"]},
            {"sort": ["event_data.port"]},
            {"statuses": ["invalid"]},
            {"page_size": 101},
            {"page_size": True},
            {"start_time": "2026-02-02T00:00:00", "end_time": "2026-01-01T00:00:00"},
            {"event_filters": [{"field": "port", "display_name": "端口", "operator": "=", "value": 80, "scroll": True}]},
        ):
            with self.subTest(request=request), self.assertRaises(ValidationError):
                ListRisksRequest.model_validate(request)
        with self.assertRaises(ValidationError):
            GetRiskOverviewRequest.model_validate({"namespace": "other"})
