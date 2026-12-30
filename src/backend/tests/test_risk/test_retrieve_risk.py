import datetime
import json
from types import SimpleNamespace
from typing import List
from unittest import mock

import sqlglot
from blueapps.utils.local import request_local
from django.conf import settings
from django.db import connection
from django.db.models import Q
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework.request import Request
from rest_framework.test import APIRequestFactory
from sqlglot import errors as sqlglot_errors

from apps.meta.constants import ConfigLevelChoices
from apps.meta.models import GlobalMetaConfig
from apps.permission.handlers.actions import ActionEnum
from services.web.common.constants import ScopeType
from services.web.databus.constants import (
    ASSET_RISK_BKBASE_RT_ID_KEY,
    ASSET_STRATEGY_BKBASE_RT_ID_KEY,
    ASSET_STRATEGY_TAG_BKBASE_RT_ID_KEY,
    ASSET_TICKET_NODE_BKBASE_RT_ID_KEY,
    ASSET_TICKET_PERMISSION_BKBASE_RT_ID_KEY,
    DORIS_EVENT_BKBASE_RT_ID_KEY,
)
from services.web.risk.constants import (
    EventFilterOperator,
    RiskDisplayStatus,
    RiskStatus,
)
from services.web.risk.exceptions import RiskEventSceneConflict
from services.web.risk.models import (
    ManualEvent,
    Risk,
    TicketNode,
    TicketPermission,
    UserType,
)
from services.web.risk.resources.risk import ListMineRisk, ListRisk
from services.web.risk.tasks import _sync_manual_event_status, _sync_manual_risk_status
from services.web.scene.constants import ResourceVisibilityType
from services.web.scene.filters import BindingMetadataHelper
from services.web.scene.models import Scene
from services.web.strategy_v2.constants import RiskLevel
from services.web.strategy_v2.models import Strategy
from tests.base import TestCase


def matched_row(risk: Risk) -> dict:
    return {
        "risk_id": risk.risk_id,
        "strategy_id": risk.strategy_id,
        "risk_level": risk.risk_level,
        "dteventtimestamp": int(risk.event_time.timestamp() * 1000),
    }


def assert_hive_sql(testcase: TestCase, sql_statements: List[str]) -> None:
    for statement in sql_statements:
        normalized = statement.replace("```", "`")
        try:
            sqlglot.parse_one(normalized, read="hive")
        except sqlglot_errors.ParseError as exc:
            testcase.fail(f"Hive SQL parse failed: {exc}\nSQL: {normalized}")
        except Exception as exc:  # pragma: no cover
            testcase.fail(f"Hive SQL parse raised unexpected error: {exc}\nSQL: {normalized}")


def bind_strategy_to_scene(strategy_id: int, scene_id) -> None:
    BindingMetadataHelper.create_resource_binding(
        resource_id=str(strategy_id),
        resource_type=ResourceVisibilityType.STRATEGY,
        scene_id=scene_id,
    )


class TestListRiskResource(TestCase):
    def setUp(self):
        super().setUp()
        self.factory = APIRequestFactory()
        self.username = "admin"
        self.bkbase_title = "bkbase-title"

        self.scene = Scene.objects.create(name="risk-list-scene")
        self.scene_id = self.scene.scene_id
        self.scene_ids_patcher = mock.patch(
            "services.web.risk.resources.risk.ScopePermission.get_scene_ids",
            autospec=True,
            return_value=[self.scene_id],
        )
        self.scene_ids_patcher.start()
        self.addCleanup(self.scene_ids_patcher.stop)
        self.authed_filter_patcher = mock.patch(
            "services.web.risk.models.Risk.authed_risk_filter", return_value=Q(), autospec=True
        )
        self.authed_filter_patcher.start()
        self.addCleanup(self.authed_filter_patcher.stop)

        self.iam_filter_patcher = mock.patch(
            "services.web.risk.models.Risk.iam_risk_filter", return_value=Q(), autospec=True
        )
        self.iam_filter_patcher.start()
        self.addCleanup(self.iam_filter_patcher.stop)

        self.bkbase_table_config = {
            ASSET_RISK_BKBASE_RT_ID_KEY: "bkdata.risk_rt",
            ASSET_STRATEGY_BKBASE_RT_ID_KEY: "bkdata.strategy_rt",
            ASSET_STRATEGY_TAG_BKBASE_RT_ID_KEY: "bkdata.strategy_tag_rt",
            ASSET_TICKET_PERMISSION_BKBASE_RT_ID_KEY: "bkdata.ticket_permission_rt",
            DORIS_EVENT_BKBASE_RT_ID_KEY: "bkdata.event_rt",
        }
        for config_key, table_id in self.bkbase_table_config.items():
            GlobalMetaConfig.set(
                config_key=config_key,
                config_value=table_id,
                config_level=ConfigLevelChoices.NAMESPACE.value,
                instance_key=settings.DEFAULT_NAMESPACE,
            )

        self.addCleanup(
            lambda: GlobalMetaConfig.objects.filter(config_key__in=self.bkbase_table_config.keys()).delete()
        )
        self.addCleanup(lambda: delattr(request_local, "request") if hasattr(request_local, "request") else None)

        self.strategy = Strategy.objects.create(
            namespace="default",
            strategy_name="strategy",
            risk_level=RiskLevel.HIGH.value,
            event_data_field_configs=[{"field_name": "ip", "display_name": "Source IP", "duplicate_field": False}],
        )
        bind_strategy_to_scene(self.strategy.strategy_id, self.scene_id)
        self.risk = Risk.objects.create(
            risk_id="risk-db",
            raw_event_id="raw",
            strategy=self.strategy,
            scene_id=self.scene_id,
            status=RiskStatus.NEW,
            title=self.bkbase_title,
            event_time=datetime.datetime(2024, 1, 1, tzinfo=datetime.timezone.utc),
            risk_level="high",
            risk_hazard="测试危害",
            risk_guidance="测试指引",
        )
        TicketPermission.objects.create(
            risk_id=self.risk.risk_id,
            action=ActionEnum.LIST_RISK.id,
            user=self.username,
            user_type=UserType.OPERATOR,
        )

    def _format_expected_table(self, table_id: str) -> str:
        parts = [part for part in table_id.split(".") if part]
        if not parts:
            return ""
        if parts[-1].strip("`").lower() != "doris":
            parts[-1] = f"{parts[-1]}.doris"
        return ".".join(f"`{part}`" for part in parts)

    def _make_request(self, query=None):
        query = query or {"page": 1, "page_size": 10}
        django_request = self.factory.get("/risks/", data=query)
        django_request.user = SimpleNamespace(username=self.username, is_authenticated=True)
        request = Request(django_request)
        request.user = django_request.user
        setattr(request_local, "request", request)
        return request

    def _call_resource(self, payload):
        request = self._make_request()
        data = self.resource.risk.list_risk(
            {"scope_type": ScopeType.SCENE, "scope_id": str(self.scene_id), **payload},
            _request=request,
        )
        return data

    def _payload(self, **kwargs):
        return {"scope_type": ScopeType.SCENE, "scope_id": str(self.scene_id), **kwargs}

    def _assert_web_snapshot_loaded_once(self, queries):
        # Web 手工置顶的 DISTINCT 计数子查询也会引用模型列，只统计实际返回快照的 SELECT。
        selects = [q["sql"] for q in queries if not q["sql"].startswith("SELECT COUNT(")]
        for field in ("event_data", "event_evidence"):
            column = f"`risk_risk`.`{field}`"
            self.assertEqual(sum(column in sql for sql in selects), 1, field)

    def test_list_risk_via_db(self):
        with CaptureQueriesContext(connection) as queries:
            data = self._call_resource({})
        self._assert_web_snapshot_loaded_once(queries)
        results = data["results"]
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["risk_id"], self.risk.risk_id)
        self.assertEqual(results[0]["scene_id"], self.scene_id)
        self.assertEqual(data["sql"], [])

    def test_list_risk_filters_by_scene_id_within_scope(self):
        """scene_id 作为业务筛选项，在权限域结果内按风险所属场景过滤"""
        another_scene = Scene.objects.create(name="risk-list-another-scene")
        another_strategy = Strategy.objects.create(
            strategy_name="another-scene-strategy", risk_level=RiskLevel.LOW.value
        )
        bind_strategy_to_scene(another_strategy.strategy_id, another_scene.scene_id)
        another_risk = Risk.objects.create(
            risk_id="risk-another-scene",
            raw_event_id="raw-another-scene",
            strategy=another_strategy,
            scene_id=another_scene.scene_id,
            status=RiskStatus.NEW,
            title="another",
            event_time=datetime.datetime(2024, 1, 2, tzinfo=datetime.timezone.utc),
            risk_level="high",
            risk_hazard="测试危害",
            risk_guidance="测试指引",
        )

        with mock.patch(
            "services.web.risk.resources.risk.ScopePermission.get_scene_ids",
            return_value=[self.scene_id, another_scene.scene_id],
        ):
            data = self._call_resource({"scene_id": str(another_scene.scene_id)})
        results = data["results"]

        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["risk_id"], another_risk.risk_id)
        self.assertEqual(results[0]["scene_id"], another_scene.scene_id)

    def test_list_risk_filters_by_scene_id_outside_scope_returns_empty(self):
        """scene_id 业务筛选不能扩大 scope 权限域"""
        another_scene = Scene.objects.create(name="risk-list-outside-scope-scene")
        another_strategy = Strategy.objects.create(
            strategy_name="outside-scope-strategy", risk_level=RiskLevel.LOW.value
        )
        bind_strategy_to_scene(another_strategy.strategy_id, another_scene.scene_id)
        Risk.objects.create(
            risk_id="risk-outside-scope-scene",
            raw_event_id="raw-outside-scope-scene",
            strategy=another_strategy,
            status=RiskStatus.NEW,
            title="outside-scope",
            event_time=datetime.datetime(2024, 1, 2, tzinfo=datetime.timezone.utc),
            risk_level="high",
            risk_hazard="测试危害",
            risk_guidance="测试指引",
        )

        data = self._call_resource({"scene_id": str(another_scene.scene_id)})

        self.assertEqual(data["results"], [])

    def test_list_risk_filters_by_multiple_scene_ids(self):
        """scene_id 支持逗号多选"""
        another_scene = Scene.objects.create(name="risk-list-multi-scene")
        another_strategy = Strategy.objects.create(strategy_name="multi-scene-strategy", risk_level=RiskLevel.LOW.value)
        bind_strategy_to_scene(another_strategy.strategy_id, another_scene.scene_id)
        another_risk = Risk.objects.create(
            risk_id="risk-multi-scene",
            raw_event_id="raw-multi-scene",
            strategy=another_strategy,
            scene_id=another_scene.scene_id,
            status=RiskStatus.NEW,
            title="multi",
            event_time=datetime.datetime(2024, 1, 2, tzinfo=datetime.timezone.utc),
            risk_level="high",
            risk_hazard="测试危害",
            risk_guidance="测试指引",
        )

        with mock.patch(
            "services.web.risk.resources.risk.ScopePermission.get_scene_ids",
            return_value=[self.scene_id, another_scene.scene_id],
        ):
            data = self._call_resource({"scene_id": f"{self.scene_id},{another_scene.scene_id}"})
        risk_ids = {item["risk_id"] for item in data["results"]}
        scene_ids = {item["scene_id"] for item in data["results"]}

        self.assertSetEqual(risk_ids, {self.risk.risk_id, another_risk.risk_id})
        self.assertSetEqual(scene_ids, {self.scene_id, another_scene.scene_id})

    def test_list_risk_via_db_event_end_time_ceils_microseconds(self):
        target_end_time = self.risk.event_time + datetime.timedelta(seconds=59, microseconds=1)
        Risk.objects.filter(pk=self.risk.pk).update(event_end_time=target_end_time)

        data = self._call_resource({})
        results = data["results"]

        self.assertEqual(len(results), 1)
        result = results[0]
        self.assertEqual(result["risk_id"], self.risk.risk_id)

        original_formatted = target_end_time.strftime("%Y-%m-%d %H:%M:%S")
        expected = target_end_time.replace(microsecond=0) + datetime.timedelta(seconds=1)
        if timezone.is_naive(expected):
            expected = timezone.make_aware(expected, timezone.get_current_timezone())
        expected_localized = timezone.localtime(expected)
        expected_formatted = expected_localized.strftime("%Y-%m-%d %H:%M:%S")

        self.assertEqual(result["event_end_time"], expected_formatted)
        self.assertNotEqual(result["event_end_time"], original_formatted)

    def test_list_risk_with_event_filters_uses_bkbase(self):
        """有 event_filters 时自动走 BKBase 路径"""
        sql_log = []

        def fake_query_sync(sql):
            sql_log.append(sql)
            if "COUNT" in sql.upper():
                return {"list": [{"count": 1}]}
            return {"list": [matched_row(self.risk)]}

        payload = {
            "event_filters": [
                {
                    "field": "ip",
                    "display_name": "Source IP",
                    "operator": EventFilterOperator.CONTAINS.value,
                    "value": "127.0.0.1",
                }
            ],
        }

        with mock.patch("bk_resource.api.bk_base.query_sync", side_effect=fake_query_sync):
            data = self._call_resource(payload)

        results = data["results"]
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["risk_id"], self.risk.risk_id)
        self.assertTrue(len(sql_log) == 2, "应走 BKBase 路径产生 SQL")

    def test_gate_type_basic_event_field_bypasses_strategy_config(self):
        """type=basic_event_field（事件字段接口返回标识）的字段不参与策略配置 gate。

        前端按 event_fields 接口返回的 type 原样回传，后端以 type 作为统一判据（兼容
        尚未录入 EVENT_BASIC_COLUMN_MAP 的未来扩展顶层列字段），无需再拼接/解析前缀。
        """
        instance = ListRisk()
        filters = [
            {
                "field": "tenant_id",
                "display_name": "租户ID(tenant_id)",
                "operator": "CONTAINS",
                "value": "t1",
                "type": "basic_event_field",
            }
        ]
        matched, _ = instance.prepare_event_query(Risk.objects.all(), filters)
        self.assertEqual(list(matched.values_list("risk_id", flat=True)), [self.risk.risk_id])

    def test_gate_rejects_unmatched_display_name(self):
        """gate 按裸名 + display_name 双重匹配；display_name 不符 → 结果为空"""
        instance = ListRisk()
        filters = [{"field": "ip", "display_name": "错误展示名", "operator": "CONTAINS", "value": "1.2.3.4"}]
        matched, _ = instance.prepare_event_query(Risk.objects.all(), filters)
        self.assertEqual(list(matched), [])

    def test_gate_basic_field_bypasses_strategy_config(self):
        """基本字段（type=basic_event_field）不参与策略配置 gate，直接放行"""
        instance = ListRisk()
        filters = [
            {
                "field": "operator",
                "display_name": "责任人",
                "operator": "CONTAINS",
                "value": "admin",
                "type": "basic_event_field",
            }
        ]
        matched, _ = instance.prepare_event_query(Risk.objects.all(), filters)
        self.assertEqual(list(matched.values_list("risk_id", flat=True)), [self.risk.risk_id])

    def test_list_risk_via_bkbase(self):
        sql_log = []

        def fake_query_sync(sql):
            sql_log.append(sql)
            print(sql)
            if "COUNT" in sql.upper():
                return {"list": [{"count": 1}]}
            return {"list": [matched_row(self.risk)]}

        # ListRisk（所有风险）仅用 IAM 权限，需 mock iam_risk_filter 以限定结果集
        iam_q = Q(risk_id=self.risk.risk_id)
        with (
            mock.patch(
                "services.web.risk.models.Risk.iam_risk_filter",
                return_value=iam_q,
            ),
            mock.patch("bk_resource.api.bk_base.query_sync", side_effect=fake_query_sync),
        ):
            data = self._call_resource(
                {
                    "title": "bkbase-title",
                    "scene_id": str(self.scene_id),
                    "event_filters": [
                        {"field": "ip", "display_name": "Source IP", "operator": "CONTAINS", "value": ""}
                    ],
                }
            )

        results = data["results"]
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["risk_id"], self.risk.risk_id)
        self.assertEqual(results[0]["scene_id"], self.scene_id)
        self.assertEqual(len(sql_log), 2)  # count + data

        risk_table = f"{self.bkbase_table_config[ASSET_RISK_BKBASE_RT_ID_KEY]}.doris"
        self.assertIn(risk_table, sql_log[0])
        self.assertIn(risk_table, sql_log[1])
        # 所有风险为 IAM 仅用，不 join ticket_permission 表
        ticket_table = f"{self.bkbase_table_config[ASSET_TICKET_PERMISSION_BKBASE_RT_ID_KEY]}.doris"
        self.assertFalse(any(ticket_table in sql for sql in sql_log))
        self.assertFalse(any("scene_resourcebinding" in sql for sql in sql_log))
        event_table = f"{self.bkbase_table_config[DORIS_EVENT_BKBASE_RT_ID_KEY]}.doris"
        self.assertTrue(any(event_table in sql for sql in sql_log))
        self.assertEqual(data["sql"], sql_log)
        assert_hive_sql(self, sql_log)

    def test_list_risk_via_bkbase_with_event_filters(self):
        sql_log = []

        def fake_query_sync(sql):
            sql_log.append(sql)
            print(sql)
            if "COUNT" in sql.upper():
                return {"list": [{"count": 1}]}
            return {"list": [matched_row(self.risk)]}

        payload = {
            "title": "bkbase-title",
            "start_time": datetime.datetime(2024, 1, 1, tzinfo=datetime.timezone.utc).isoformat(),
            "end_time": datetime.datetime(2024, 1, 2, tzinfo=datetime.timezone.utc).isoformat(),
            "event_filters": [
                {
                    "field": "ip",
                    "display_name": "Source IP",
                    "operator": EventFilterOperator.CONTAINS.value,
                    "value": "127.0.0.1",
                }
            ],
        }

        with mock.patch("bk_resource.api.bk_base.query_sync", side_effect=fake_query_sync):
            data = self._call_resource(payload)

        results = data["results"]
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["risk_id"], self.risk.risk_id)
        normalized_sql = [sql.replace("`", "") for sql in sql_log]
        self.assertTrue(any(("JSON_EXTRACT" in sql) or ("GET_JSON_OBJECT" in sql) for sql in normalized_sql))
        self.assertTrue(any("matched_event.strategy_id = base_query.strategy_id" in sql for sql in normalized_sql))
        self.assertTrue(any("matched_event.raw_event_id = base_query.raw_event_id" in sql for sql in normalized_sql))
        self.assertTrue(any("matched_event.dteventtimestamp >=" in sql for sql in normalized_sql))
        for sql in normalized_sql:
            self.assertIn("matched_event.dteventtimestamp <= COALESCE(base_query.event_end_time_timestamp", sql)
            self.assertIn("CASE WHEN base_query.status = 'closed'", sql)
            self.assertIn("UNIX_TIMESTAMP(CURRENT_TIMESTAMP())", sql)
            self.assertIn("other_risk.risk_id IS NULL", sql)
            self.assertIn("other_risk.scene_id <> base_query.scene_id", sql)
            self.assertNotIn("strategy_rule", sql)
        self.assertTrue(any("matched_event_src_base.thedate >=" in sql for sql in normalized_sql))
        self.assertFalse(any("base_query.thedate" in sql for sql in normalized_sql))

        event_table = self._format_expected_table(self.bkbase_table_config[DORIS_EVENT_BKBASE_RT_ID_KEY]).replace(
            "`", ""
        )
        self.assertTrue(any(event_table in sql for sql in normalized_sql))
        self.assertEqual(data["sql"], sql_log)
        assert_hive_sql(self, sql_log)

    def test_list_risk_via_bkbase_returns_filtered_event_data(self):
        sql_log = []
        matched_event = {"ip": "127.0.0.1"}

        def fake_query_sync(sql):
            sql_log.append(sql)
            if "COUNT" in sql.upper():
                return {"list": [{"count": 1}]}
            return {
                "list": [
                    {
                        "risk_id": self.risk.risk_id,
                        "strategy_id": self.risk.strategy_id,
                        "raw_event_id": self.risk.raw_event_id,
                        "dteventtimestamp": 1704067200000,
                        "__matched_event_data": json.dumps(matched_event),
                    }
                ]
            }

        payload = {
            "title": "bkbase-title",
            "event_filters": [
                {
                    "field": "ip",
                    "display_name": "Source IP",
                    "operator": EventFilterOperator.EQUAL.value,
                    "value": "127.0.0.1",
                }
            ],
        }

        with mock.patch("bk_resource.api.bk_base.query_sync", side_effect=fake_query_sync), CaptureQueriesContext(
            connection
        ) as queries:
            data = self._call_resource(payload)

        self._assert_web_snapshot_loaded_once(queries)
        self.assertEqual(len(sql_log), 2)
        _, data_sql = sql_log
        self.assertIn("__matched_event_data", data_sql)
        assert_hive_sql(self, sql_log)

        results = data["results"]
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["risk_id"], self.risk.risk_id)
        self.assertEqual(results[0]["event_data"], matched_event)

    def test_list_rejects_cross_scene_event_missing_from_asset_snapshot(self):
        Risk.objects.create(
            risk_id="not-synced",
            strategy=self.strategy,
            raw_event_id=self.risk.raw_event_id,
            scene_id=self.scene_id + 1,
            event_time=self.risk.event_time,
            event_end_time=self.risk.event_time,
        )
        row = {"risk_id": self.risk.pk, "dteventtimestamp": 1704067200000, "__matched_event_data": {"ip": "other"}}
        with mock.patch("bk_resource.api.bk_base.query_sync", side_effect=[{"list": [{"count": 1}]}, {"list": [row]}]):
            with self.assertRaises(RiskEventSceneConflict):
                ListRisk().retrieve_via_bkbase(
                    base_queryset=Risk.objects.filter(pk=self.risk.pk),
                    request=self._make_request(),
                    order_fields=["risk_id"],
                    event_filters=[{"field": "ip", "operator": "=", "value": "other"}],
                    prepend_unsynced=False,
                )

    def test_list_risk_via_bkbase_dedupes_join_rows_before_pagination(self):
        sql_log = []

        def fake_query_sync(sql):
            sql_log.append(sql)
            if "COUNT" in sql.upper():
                return {"list": [{"count": 2}]}
            return {
                "list": [
                    {
                        "risk_id": self.risk.risk_id,
                        "strategy_id": self.risk.strategy_id,
                        "raw_event_id": self.risk.raw_event_id,
                        "dteventtimestamp": 1704067200000,
                        "__matched_event_data": json.dumps({"ip": "127.0.0.1"}),
                    }
                ]
            }

        payload = {
            "title": "bkbase-title",
            "sort": ["-last_operate_time", "-risk_id"],
            "event_filters": [
                {
                    "field": "ip",
                    "display_name": "Source IP",
                    "operator": EventFilterOperator.CONTAINS.value,
                    "value": "127.0",
                }
            ],
        }

        with mock.patch("bk_resource.api.bk_base.query_sync", side_effect=fake_query_sync):
            data = self._call_resource(payload)

        self.assertEqual(len(sql_log), 2)
        assert_hive_sql(self, sql_log)
        self.assertEqual(len(data["results"]), 1)
        self.assertEqual(data["results"][0]["risk_id"], self.risk.risk_id)

    def test_list_risk_via_bkbase_order_by_event_data_field(self):
        sql_log = []

        def fake_query_sync(sql):
            sql_log.append(sql)
            if "COUNT" in sql.upper():
                return {"list": [{"count": 1}]}
            return {
                "list": [
                    {
                        "risk_id": self.risk.risk_id,
                        "strategy_id": self.risk.strategy_id,
                        "raw_event_id": self.risk.raw_event_id,
                        "__order_event_field": "192.168.0.1",
                        "dteventtimestamp": 1704067200000,
                        "__matched_event_data": json.dumps({"ip": "192.168.0.1"}),
                    }
                ]
            }

        payload = {
            "title": "bkbase-title",
            "sort": ["-event_data.ip"],
            "event_filters": [
                {
                    "field": "ip",
                    "display_name": "Source IP",
                    "operator": EventFilterOperator.CONTAINS.value,
                    "value": "192.168",
                }
            ],
        }

        with mock.patch("bk_resource.api.bk_base.query_sync", side_effect=fake_query_sync):
            data = self._call_resource(payload)

        self.assertEqual(len(sql_log), 2)
        assert_hive_sql(self, sql_log)

        results = data["results"]
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["risk_id"], self.risk.risk_id)

    def test_list_risk_via_bkbase_with_numeric_event_filter(self):
        sql_log = []

        def fake_query_sync(sql):
            sql_log.append(sql)
            print(sql)
            if "COUNT" in sql.upper():
                return {"list": [{"count": 1}]}
            return {"list": [matched_row(self.risk)]}

        payload = {
            "title": "bkbase-title",
            "event_filters": [
                {
                    "field": "ip",
                    "display_name": "Source IP",
                    "operator": EventFilterOperator.GREATER_THAN.value,
                    "value": "1.5",
                }
            ],
        }

        with mock.patch("bk_resource.api.bk_base.query_sync", side_effect=fake_query_sync):
            data = self._call_resource(payload)

        results = data["results"]
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["risk_id"], self.risk.risk_id)
        normalized_sql = [sql.replace("`", "") for sql in sql_log]
        combined_sql = " ".join(normalized_sql)
        self.assertIn("CAST(JSON_EXTRACT_STRING", combined_sql)
        self.assertIn("> 1.5", combined_sql)
        self.assertNotIn("> '1.5'", combined_sql)
        self.assertEqual(data["sql"], sql_log)
        assert_hive_sql(self, sql_log)

    def test_list_risk_via_bkbase_with_duplicate_field(self):
        sql_log = []
        self.strategy.event_data_field_configs = [
            {"field_name": "ip", "display_name": "Source IP", "duplicate_field": False},
            {"field_name": "user", "display_name": "User", "duplicate_field": True},
        ]
        self.strategy.save(update_fields=["event_data_field_configs"])

        def fake_query_sync(sql):
            sql_log.append(sql)
            print(sql)
            if "COUNT" in sql.upper():
                return {"list": [{"count": 1}]}
            return {"list": [matched_row(self.risk)]}

        payload = {
            "title": "bkbase-title",
            "sort": ["-event_data.user"],
            # 期望：thedate 应加在 base 层（risk_event_0_base）
            "start_time": datetime.datetime(2024, 1, 1, tzinfo=datetime.timezone.utc).isoformat(),
            "end_time": datetime.datetime(2024, 1, 2, tzinfo=datetime.timezone.utc).isoformat(),
            "event_filters": [
                {
                    "field": "user",
                    "display_name": "User",
                    "operator": EventFilterOperator.EQUAL.value,
                    "value": "tester",
                },
                {
                    "field": "ip",
                    "display_name": "Source IP",
                    "operator": EventFilterOperator.EQUAL.value,
                    "value": "127.0.0.1",
                },
            ],
        }

        with mock.patch("bk_resource.api.bk_base.query_sync", side_effect=fake_query_sync):
            data = self._call_resource(payload)

        results = data["results"]
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["risk_id"], self.risk.risk_id)

        count_sql, data_sql = data["sql"]
        window_fragment = "ROW_NUMBER() OVER (PARTITION BY base_query.risk_id, matched_event.__event_group"
        self.assertNotIn("ROW_NUMBER()", count_sql)
        self.assertIn("SELECT DISTINCT base_query.risk_id", count_sql)
        self.assertIn("JSON_EXTRACT_STRING(matched_event_src.event_data, '$.user')", count_sql)
        self.assertIn("JSON_EXTRACT_STRING(matched_event_src.event_data, '$.ip')", count_sql)
        # thedate 应在 base 层过滤
        normalized_count_sql = count_sql.replace("`", "")
        self.assertIn("matched_event_src_base.thedate >=", normalized_count_sql)
        self.assertIn("matched_event_src_base.thedate <=", normalized_count_sql)
        self.assertIn(window_fragment, data_sql)
        self.assertIn("JSON_EXTRACT_STRING(matched_event_src.event_data, '$.user')", data_sql)
        normalized_data_sql = data_sql.replace("`", "")
        self.assertIn("matched_event_src_base.thedate >=", normalized_data_sql)
        self.assertIn("matched_event_src_base.thedate <=", normalized_data_sql)
        assert_hive_sql(self, data["sql"])

    def test_list_risk_via_bkbase_with_duplicate_basic_field(self):
        sql_log = []
        self.strategy.event_data_field_configs = [
            {"field_name": "user", "display_name": "User", "duplicate_field": True}
        ]
        self.strategy.event_basic_field_configs = [
            {"field_name": "raw_event_id", "display_name": "Raw Event ID", "duplicate_field": True}
        ]
        self.strategy.save(update_fields=["event_data_field_configs", "event_basic_field_configs"])

        def fake_query_sync(sql):
            sql_log.append(sql)
            print(sql)
            if "COUNT" in sql.upper():
                return {"list": [{"count": 1}]}
            return {"list": [matched_row(self.risk)]}

        payload = {
            "title": "bkbase-title",
            "sort": ["-event_data.user"],
            # 期望：thedate 应加在 base 层（risk_event_0_base）
            "start_time": datetime.datetime(2024, 1, 1, tzinfo=datetime.timezone.utc).isoformat(),
            "end_time": datetime.datetime(2024, 1, 2, tzinfo=datetime.timezone.utc).isoformat(),
            "event_filters": [
                {
                    "field": "user",
                    "display_name": "User",
                    "operator": EventFilterOperator.EQUAL.value,
                    "value": "tester",
                }
            ],
        }

        with mock.patch("bk_resource.api.bk_base.query_sync", side_effect=fake_query_sync):
            data = self._call_resource(payload)

        results = data["results"]
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["risk_id"], self.risk.risk_id)

        combined_sql = " ".join(sql_log)
        self.assertIn("ROW_NUMBER() OVER", combined_sql)
        self.assertIn("matched_event_src.raw_event_id", combined_sql)
        normalized_sql = combined_sql.replace("`", "")
        self.assertIn("matched_event_src_base.thedate >=", normalized_sql)
        self.assertIn("matched_event_src_base.thedate <=", normalized_sql)
        self.assertEqual(data["sql"], sql_log)
        assert_hive_sql(self, sql_log)

    def test_list_risk_via_bkbase_without_duplicate_fields(self):
        sql_log = []
        self.strategy.event_data_field_configs = [
            {"field_name": "user", "display_name": "User", "duplicate_field": False}
        ]
        self.strategy.event_basic_field_configs = [
            {"field_name": "raw_event_id", "display_name": "Raw Event ID", "duplicate_field": False}
        ]
        self.strategy.save(update_fields=["event_data_field_configs", "event_basic_field_configs"])

        def fake_query_sync(sql):
            sql_log.append(sql)
            print(sql)
            if "COUNT" in sql.upper():
                return {"list": [{"count": 1}]}
            return {"list": [matched_row(self.risk)]}

        payload = {
            "title": "bkbase-title",
            # 无去重：thedate 应在 risk_event_0 基础子查询处
            "start_time": datetime.datetime(2024, 1, 1, tzinfo=datetime.timezone.utc).isoformat(),
            "end_time": datetime.datetime(2024, 1, 2, tzinfo=datetime.timezone.utc).isoformat(),
            "event_filters": [
                {
                    "field": "user",
                    "display_name": "User",
                    "operator": EventFilterOperator.EQUAL.value,
                    "value": "tester",
                }
            ],
        }

        with mock.patch("bk_resource.api.bk_base.query_sync", side_effect=fake_query_sync):
            data = self._call_resource(payload)

        results = data["results"]
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["risk_id"], self.risk.risk_id)

        combined_sql = " ".join(sql_log)
        self.assertIn("ROW_NUMBER() OVER", combined_sql)
        self.assertIn("PARTITION BY base_query.risk_id ORDER BY matched_event.dteventtimestamp DESC", combined_sql)
        self.assertNotIn("__event_group", combined_sql)
        normalized_sql = combined_sql.replace("`", "")
        self.assertIn("matched_event_src_base.thedate >=", normalized_sql)
        self.assertIn("matched_event_src_base.thedate <=", normalized_sql)
        self.assertEqual(data["sql"], sql_log)
        assert_hive_sql(self, sql_log)

    def test_list_risk_via_bkbase_with_risk_level(self):
        sql_log = []

        def fake_query_sync(sql):
            sql_log.append(sql)
            print(sql)
            if "COUNT" in sql.upper():
                return {"list": [{"count": 1}]}
            return {"list": [matched_row(self.risk)]}

        payload = {
            "title": "bkbase-title",
            "risk_level": RiskLevel.HIGH.value,
            "sort": ["-risk_level", "-event_time"],
            "event_filters": [{"field": "ip", "display_name": "Source IP", "operator": "CONTAINS", "value": ""}],
        }

        with mock.patch("bk_resource.api.bk_base.query_sync", side_effect=fake_query_sync):
            data = self._call_resource(payload)

        results = data["results"]
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["risk_id"], self.risk.risk_id)

        data_sql = sql_log[1]
        data_sql_normalized = data_sql.replace("`", "")
        self.assertIn("ORDER BY CASE WHEN ranked_risk.risk_level", data_sql_normalized)
        self.assertIn("ELSE -1 END DESC", data_sql_normalized)
        self.assertEqual(data["sql"], sql_log)
        assert_hive_sql(self, sql_log)

    def test_list_risk_event_filters_without_matching_strategy_field(self):
        Strategy.objects.create(
            namespace="default",
            strategy_name="other strategy",
            risk_level=RiskLevel.HIGH.value,
            event_data_field_configs=[{"field_name": "address", "display_name": "Address"}],
        )
        payload = {
            "event_filters": [
                {
                    "field": "unknown",
                    "display_name": "Unknown Field",
                    "operator": EventFilterOperator.CONTAINS.value,
                    "value": "value",
                },
            ],
        }

        data = self._call_resource(payload)

        self.assertEqual(len(data["results"]), 0)
        self.assertEqual(data["sql"], [])

    def test_list_risk_via_bkbase_with_full_payload(self):
        sql_log: List[str] = []

        extra_risk = Risk.objects.create(
            risk_id="risk-bkbase-full",
            raw_event_id="raw-full",
            strategy=self.strategy,
            scene_id=self.scene_id,
            status=RiskStatus.NEW,
            title="bkbase-full-title",
            event_time=datetime.datetime(2025, 6, 1, tzinfo=datetime.timezone.utc),
            risk_level="high",
            risk_hazard="测试危害",
            risk_guidance="测试指引",
        )
        TicketPermission.objects.create(
            risk_id=extra_risk.risk_id,
            action=ActionEnum.LIST_RISK.id,
            user=self.username,
            user_type=UserType.OPERATOR,
        )

        def fake_query_sync(sql):
            sql_log.append(sql)
            print(sql)
            if "COUNT" in sql.upper():
                return {"list": [{"count": 1}]}
            return {"list": [matched_row(extra_risk)]}

        payload = {
            "risk_id": "",
            "tags": "",
            "start_time": "2025-04-20 17:48:16",
            "end_time": "2025-10-20 17:48:16",
            "strategy_id": "",
            "operator": "",
            "status": "",
            "event_content": "",
            "risk_level": "",
            "title": "bkbase-full-title",
            "notice_users": "",
            "event_filters": [{"field": "ip", "display_name": "Source IP", "operator": "CONTAINS", "value": ""}],
        }

        with mock.patch("bk_resource.api.bk_base.query_sync", side_effect=fake_query_sync):
            data = self._call_resource(payload)

        results = data["results"]
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["risk_id"], extra_risk.risk_id)
        self.assertEqual(len(sql_log), 2)
        combined_sql = " ".join(sql_log)
        self.assertIn("2025-04-20", combined_sql)
        self.assertIn("2025-10-20", combined_sql)
        event_table = f"{self.bkbase_table_config[DORIS_EVENT_BKBASE_RT_ID_KEY]}.doris"
        self.assertTrue(any(event_table in sql for sql in sql_log))
        self.assertEqual(data["sql"], sql_log)
        assert_hive_sql(self, sql_log)

    def test_list_risk_via_bkbase_with_display_status_filter(self):
        """传入具体 status 值时，BkBase SQL 中应包含 display_status 筛选条件"""
        # 创建一条 display_status=CLOSED 的风险
        closed_risk = Risk.objects.create(
            risk_id="risk-closed-display",
            raw_event_id="raw-closed",
            strategy=self.strategy,
            scene_id=self.scene_id,
            status=RiskStatus.CLOSED,
            display_status=RiskDisplayStatus.CLOSED,
            title=self.bkbase_title,
            event_time=datetime.datetime(2024, 1, 1, tzinfo=datetime.timezone.utc),
            risk_level="high",
            risk_hazard="测试危害",
            risk_guidance="测试指引",
        )
        TicketPermission.objects.create(
            risk_id=closed_risk.risk_id,
            action=ActionEnum.LIST_RISK.id,
            user=self.username,
            user_type=UserType.OPERATOR,
        )
        sql_log: List[str] = []

        def fake_query_sync(sql):
            sql_log.append(sql)
            if "COUNT" in sql.upper():
                return {"list": [{"count": 1}]}
            return {"list": [matched_row(closed_risk)]}

        payload = {
            "status": RiskDisplayStatus.CLOSED,
            "event_filters": [{"field": "ip", "display_name": "Source IP", "operator": "CONTAINS", "value": ""}],
        }

        with mock.patch("bk_resource.api.bk_base.query_sync", side_effect=fake_query_sync):
            data = self._call_resource(payload)

        results = data["results"]
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["risk_id"], closed_risk.risk_id)
        # 验证 BkBase SQL 中包含 display_status 筛选条件
        self.assertEqual(len(sql_log), 2)
        combined_sql = " ".join(sql_log).replace("`", "")
        self.assertIn("display_status", combined_sql)
        self.assertIn(RiskDisplayStatus.CLOSED, combined_sql)
        self.assertEqual(data["sql"], sql_log)
        assert_hive_sql(self, sql_log)

    def test_list_risk_via_db_with_display_status_filter(self):
        """DB 路径下传入 status 时，应通过 display_status 字段筛选"""
        # setUp 中的 risk 默认 display_status=NEW
        closed_risk = Risk.objects.create(
            risk_id="risk-closed-db",
            raw_event_id="raw-closed-db",
            strategy=self.strategy,
            scene_id=self.scene_id,
            status=RiskStatus.CLOSED,
            display_status=RiskDisplayStatus.CLOSED,
            title="closed-risk",
            event_time=datetime.datetime(2024, 1, 1, tzinfo=datetime.timezone.utc),
            risk_level="high",
            risk_hazard="测试危害",
            risk_guidance="测试指引",
        )
        TicketPermission.objects.create(
            risk_id=closed_risk.risk_id,
            action=ActionEnum.LIST_RISK.id,
            user=self.username,
            user_type=UserType.OPERATOR,
        )

        # 传入 status=closed，应只返回 display_status=closed 的风险
        data = self._call_resource({"status": RiskDisplayStatus.CLOSED})
        results = data["results"]
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["risk_id"], closed_risk.risk_id)

        # 传入 status=new，应只返回 display_status=new 的风险（setUp 中的 risk）
        data = self._call_resource({"status": RiskDisplayStatus.NEW})
        results = data["results"]
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["risk_id"], self.risk.risk_id)

    def test_list_risk_via_bkbase_with_multiple_display_status(self):
        """传入多个 status 值时，BkBase SQL 中应包含多个 display_status 筛选条件"""
        sql_log: List[str] = []

        def fake_query_sync(sql):
            sql_log.append(sql)
            if "COUNT" in sql.upper():
                return {"list": [{"count": 1}]}
            return {"list": [matched_row(self.risk)]}

        # 逗号分隔传入多个 status
        payload = {
            "status": f"{RiskDisplayStatus.NEW},{RiskDisplayStatus.CLOSED}",
            "event_filters": [{"field": "ip", "display_name": "Source IP", "operator": "CONTAINS", "value": ""}],
        }

        with mock.patch("bk_resource.api.bk_base.query_sync", side_effect=fake_query_sync):
            self._call_resource(payload)

        self.assertEqual(len(sql_log), 2)
        combined_sql = " ".join(sql_log).replace("`", "")
        # 验证 SQL 中包含 display_status 筛选
        self.assertIn("display_status", combined_sql)
        self.assertIn(RiskDisplayStatus.NEW, combined_sql)
        self.assertIn(RiskDisplayStatus.CLOSED, combined_sql)
        assert_hive_sql(self, sql_log)

    def test_list_risk_via_bkbase_prioritizes_manual_unsynced(self):
        manual_risk = Risk.objects.create(
            risk_id="risk-manual-unsynced",
            raw_event_id="raw-manual",
            strategy=self.strategy,
            scene_id=self.scene_id,
            status=RiskStatus.NEW,
            title=self.bkbase_title,
            event_time=datetime.datetime(2023, 12, 31, tzinfo=datetime.timezone.utc),
            manual_synced=False,
            display_status=RiskDisplayStatus.STAND_BY,
            risk_level="high",
            risk_hazard="测试危害",
            risk_guidance="测试指引",
        )
        sql_log: List[str] = []

        def fake_query_sync(sql):
            sql_log.append(sql)
            if "COUNT" in sql.upper():
                return {"list": [{"count": 1}]}
            return {"list": [matched_row(self.risk)]}

        request_first = self._make_request({"page": 1, "page_size": 1})
        bkbase_payload = {
            "scope_type": ScopeType.SCENE,
            "scope_id": str(self.scene_id),
            "title": "bkbase-title",
            "event_filters": [{"field": "ip", "display_name": "Source IP", "operator": "CONTAINS", "value": ""}],
        }
        with mock.patch("bk_resource.api.bk_base.query_sync", side_effect=fake_query_sync):
            data = self.resource.risk.list_risk(bkbase_payload, _request=request_first)

        self.assertEqual(data["total"], 2)
        self.assertEqual(data["num_pages"], 2)
        self.assertEqual([item["risk_id"] for item in data["results"]], [manual_risk.risk_id])
        self.assertEqual(data["results"][0]["status"], "stand_by")
        self.assertTrue(any("count" in sql.lower() for sql in data["sql"]))

        sql_log_second: List[str] = []

        def fake_query_sync_second(sql):
            sql_log_second.append(sql)
            if "COUNT" in sql.upper():
                return {"list": [{"count": 1}]}
            return {"list": [matched_row(self.risk)]}

        request_second = self._make_request({"page": 2, "page_size": 1})
        with mock.patch("bk_resource.api.bk_base.query_sync", side_effect=fake_query_sync_second):
            data_second = self.resource.risk.list_risk(bkbase_payload, _request=request_second)

        self.assertEqual([item["risk_id"] for item in data_second["results"]], [self.risk.risk_id])
        self.assertEqual(data_second["total"], 2)
        self.assertEqual(data_second["num_pages"], 2)
        self.assertEqual(data_second["results"][0]["status"], RiskStatus.NEW)

    def test_list_risk_via_bkbase_prioritizes_manual_unsynced_with_event_filters(self):
        manual_risk = Risk.objects.create(
            risk_id="risk-manual-unsynced-event-filter",
            raw_event_id="raw-manual",
            strategy=self.strategy,
            scene_id=self.scene_id,
            status=RiskStatus.NEW,
            title=self.bkbase_title,
            event_time=datetime.datetime(2023, 12, 31, tzinfo=datetime.timezone.utc),
            manual_synced=False,
            display_status=RiskDisplayStatus.STAND_BY,
            risk_level="high",
            risk_hazard="测试危害",
            risk_guidance="测试指引",
        )
        sql_log: List[str] = []

        def fake_query_sync(sql):
            sql_log.append(sql)
            if "COUNT" in sql.upper():
                return {"list": [{"count": 1}]}
            return {"list": [matched_row(self.risk)]}

        payload = {
            "scope_type": ScopeType.SCENE,
            "scope_id": str(self.scene_id),
            "title": "bkbase-title",
            "event_filters": [
                {
                    "field": "ip",
                    "display_name": "Source IP",
                    "operator": EventFilterOperator.CONTAINS.value,
                    "value": "127.0.0.1",
                }
            ],
        }

        request_first = self._make_request({"page": 1, "page_size": 1})
        with mock.patch("bk_resource.api.bk_base.query_sync", side_effect=fake_query_sync):
            data = self.resource.risk.list_risk(payload, _request=request_first)

        self.assertEqual([item["risk_id"] for item in data["results"]], [manual_risk.risk_id])
        self.assertEqual(data["results"][0]["status"], "stand_by")

        request_second = self._make_request({"page": 2, "page_size": 1})
        sql_log_second: List[str] = []

        def fake_query_sync_second(sql):
            sql_log_second.append(sql)
            if "COUNT" in sql.upper():
                return {"list": [{"count": 1}]}
            return {"list": [matched_row(self.risk)]}

        with mock.patch("bk_resource.api.bk_base.query_sync", side_effect=fake_query_sync_second):
            data_second = self.resource.risk.list_risk(payload, _request=request_second)

        self.assertEqual([item["risk_id"] for item in data_second["results"]], [self.risk.risk_id])
        self.assertEqual(data_second["results"][0]["status"], RiskStatus.NEW)

    # ──── 排序 ────

    def _create_sort_data(self):
        """创建多风险等级数据用于排序测试"""
        strategy_mid = Strategy.objects.create(strategy_id=202, strategy_name="S-MID", risk_level=RiskLevel.MIDDLE)
        strategy_low = Strategy.objects.create(strategy_id=203, strategy_name="S-LOW", risk_level=RiskLevel.LOW)
        bind_strategy_to_scene(strategy_mid.strategy_id, self.scene_id)
        bind_strategy_to_scene(strategy_low.strategy_id, self.scene_id)
        Risk.objects.create(
            risk_id="risk-mid",
            raw_event_id="raw-mid",
            strategy=strategy_mid,
            scene_id=self.scene_id,
            status=RiskStatus.NEW,
            display_status=RiskDisplayStatus.NEW,
            event_time=datetime.datetime(2024, 1, 2, tzinfo=datetime.timezone.utc),
            risk_level="middle",
            risk_hazard="测试危害",
            risk_guidance="测试指引",
        )
        Risk.objects.create(
            risk_id="risk-low",
            raw_event_id="raw-low",
            strategy=strategy_low,
            scene_id=self.scene_id,
            status=RiskStatus.NEW,
            display_status=RiskDisplayStatus.NEW,
            event_time=datetime.datetime(2024, 1, 3, tzinfo=datetime.timezone.utc),
            risk_level="low",
            risk_hazard="测试危害",
            risk_guidance="测试指引",
        )

    def test_list_risk_sort_by_strategy_level_desc(self):
        """风险等级逆序 HIGH > MIDDLE > LOW"""
        self._create_sort_data()
        request = self._make_request()
        data = self.resource.risk.list_risk(self._payload(sort=["-risk_level", "-event_time"]), _request=request)
        ids = [r["risk_id"] for r in data["results"]]
        self.assertEqual(ids, [self.risk.risk_id, "risk-mid", "risk-low"])

    def test_list_risk_sort_by_strategy_level_asc(self):
        """风险等级正序 LOW < MIDDLE < HIGH"""
        self._create_sort_data()
        request = self._make_request()
        data = self.resource.risk.list_risk(self._payload(sort=["risk_level", "-event_time"]), _request=request)
        ids = [r["risk_id"] for r in data["results"]]
        self.assertEqual(ids, ["risk-low", "risk-mid", self.risk.risk_id])

    def test_list_risk_multi_sort_risk_level_desc_event_time_desc(self):
        """多字段排序: sort=['-risk_level', '-event_time']"""
        self._create_sort_data()
        request = self._make_request()
        data = self.resource.risk.list_risk(self._payload(sort=["-risk_level", "-event_time"]), _request=request)
        ids = [r["risk_id"] for r in data["results"]]
        self.assertEqual(ids[0], self.risk.risk_id)
        self.assertEqual(ids[-1], "risk-low")

    def test_list_risk_multi_sort_event_time_desc_risk_id_desc(self):
        """多字段排序: sort=['-event_time', '-risk_id']"""
        self._create_sort_data()
        request = self._make_request()
        data = self.resource.risk.list_risk(self._payload(sort=["-event_time", "-risk_id"]), _request=request)
        ids = [r["risk_id"] for r in data["results"]]
        self.assertEqual(ids, ["risk-low", "risk-mid", self.risk.risk_id])

    def test_list_risk_multi_sort_display_status_asc_event_time_desc(self):
        """多字段排序: sort=['display_status', '-event_time'] 常规字段 + 事件时间"""
        self._create_sort_data()
        request = self._make_request()
        data = self.resource.risk.list_risk(self._payload(sort=["display_status", "-event_time"]), _request=request)
        statuses = [r["status"] for r in data["results"]]
        # list_risk 过滤掉了 CLOSED 状态，只包含 NEW/PROCESSING/FOR_APPROVE/AUTO_PROCESS/AWAIT_PROCESS
        # 按字母顺序：auto_process < await_deal < for_approve < new < processing
        for i in range(len(statuses) - 1):
            self.assertLessEqual(statuses[i], statuses[i + 1])

    def test_list_risk_sort_risk_level_with_event_time(self):
        """风险等级+事件时间排序"""
        self._create_sort_data()
        request = self._make_request()
        data = self.resource.risk.list_risk(self._payload(sort=["-risk_level", "-event_time"]), _request=request)
        ids = [r["risk_id"] for r in data["results"]]
        self.assertEqual(ids[0], self.risk.risk_id)
        self.assertEqual(ids[-1], "risk-low")

    # ──── load_risks / IAM ────

    def test_list_risk_load_risks_returns_plain_queryset(self):
        """ListRisk.load_risks 应返回不带注解的纯净 QuerySet"""
        from services.web.risk.resources import ListRisk

        qs = ListRisk().load_risks({})
        risk = qs.first()
        self.assertFalse(hasattr(risk, "event_content_short"))
        self.assertFalse(hasattr(risk, "_has_report"))

    def test_list_risk_uses_iam_only(self):
        """ListRisk 使用 iam_risk_filter"""
        request = self._make_request()
        self.resource.risk.list_risk(self._payload(sort=["-event_time"]), _request=request)
        self.iam_filter_patcher.target.iam_risk_filter.assert_called()

    def test_list_risk_scene_scope_excludes_pending_confirm(self):
        """场景风险视图（带 scope）应排除待确认状态，待确认由独立列表承载"""
        from services.web.risk.constants import RiskDisplayStatus

        pending_risk = Risk.objects.create(
            risk_id="risk-pending-confirm",
            raw_event_id="raw-pending",
            strategy=self.strategy,
            scene_id=self.scene_id,
            status=RiskStatus.PENDING_CONFIRM,
            display_status=RiskDisplayStatus.PENDING_CONFIRM,
            title="pending",
            event_time=datetime.datetime(2024, 1, 3, tzinfo=datetime.timezone.utc),
            risk_level="high",
            risk_hazard="测试危害",
            risk_guidance="测试指引",
        )
        TicketPermission.objects.create(
            risk_id=pending_risk.risk_id,
            action=ActionEnum.LIST_RISK.id,
            user=self.username,
            user_type=UserType.OPERATOR,
        )

        data = self._call_resource({})
        risk_ids = [item["risk_id"] for item in data["results"]]
        self.assertNotIn(pending_risk.risk_id, risk_ids)
        self.assertIn(self.risk.risk_id, risk_ids)

    def test_list_risk_without_scope_keeps_pending_confirm(self):
        """所有风险视图不传 scope，需保留待确认状态"""
        pending_risk = Risk.objects.create(
            risk_id="risk-pending-confirm-all",
            raw_event_id="raw-pending-all",
            strategy=self.strategy,
            scene_id=self.scene_id,
            status=RiskStatus.PENDING_CONFIRM,
            title="pending-all",
            event_time=datetime.datetime(2024, 1, 3, tzinfo=datetime.timezone.utc),
            risk_level="high",
            risk_hazard="测试危害",
            risk_guidance="测试指引",
        )
        TicketPermission.objects.create(
            risk_id=pending_risk.risk_id,
            action=ActionEnum.LIST_RISK.id,
            user=self.username,
            user_type=UserType.OPERATOR,
        )

        request = self._make_request()
        data = self.resource.risk.list_risk({}, _request=request)
        risk_ids = [item["risk_id"] for item in data["results"]]
        self.assertIn(pending_risk.risk_id, risk_ids)

    def test_pending_confirm_list_with_scope_not_emptied(self):
        """待我确认列表带 scope 查询时，不能被场景视图的待确认排除逻辑清空"""
        from services.web.risk.constants import RiskDisplayStatus
        from services.web.risk.resources.risk import ListPendingConfirmRisk

        pending_risk = Risk.objects.create(
            risk_id="risk-pending-confirm-scope",
            raw_event_id="raw-pending-scope",
            strategy=self.strategy,
            scene_id=self.scene_id,
            status=RiskStatus.PENDING_CONFIRM,
            display_status=RiskDisplayStatus.PENDING_CONFIRM,
            title="pending-scope",
            event_time=datetime.datetime(2024, 1, 4, tzinfo=datetime.timezone.utc),
            risk_level="high",
            risk_hazard="测试危害",
            risk_guidance="测试指引",
            confirmer=[self.username],
        )

        request = self._make_request()
        data = ListPendingConfirmRisk().perform_request(
            {
                "scope_type": ScopeType.SCENE,
                "scope_id": str(self.scene_id),
                "order_fields": [],
                "use_bkbase": False,
                "event_filters": [],
                "scene_id": [],
                "_request": request,
            }
        )
        risk_ids = [item["risk_id"] for item in data["results"]]
        self.assertIn(pending_risk.risk_id, risk_ids)

    # ──── Tags / Strategy ────

    def test_scene_risk_view_type_maps_to_list_risk(self):
        """场景视图与全部视图共用 ListRisk，待确认的排除由 scope 过滤在 ListRisk.perform_request 内完成"""
        from services.web.risk.constants import RiskViewType
        from services.web.risk.resources.risk import ListRisk, ListRiskMetaBase

        self.assertIs(ListRiskMetaBase.risk_cls_map[RiskViewType.SCENE.value], ListRisk)

    def test_list_risk_tags_no_memory_materialization(self):
        """ListRiskTags 应使用子查询而非将 risk_id 物化到内存"""
        from apps.meta.models import Tag
        from services.web.risk.resources.risk import ListRiskTags
        from services.web.scene.models import Scene
        from services.web.strategy_v2.models import StrategyTag

        tag = Tag.objects.create(tag_name="test-tag")
        StrategyTag.objects.create(strategy=self.strategy, tag=tag)
        other_scene = Scene.objects.create(name="other-risk-tag-scene")
        other_strategy = Strategy.objects.create(strategy_name="other-strategy", risk_level=RiskLevel.LOW.value)
        bind_strategy_to_scene(other_strategy.strategy_id, other_scene.scene_id)
        Risk.objects.create(
            risk_id="risk-other-tag",
            raw_event_id="raw-other-tag",
            strategy=other_strategy,
            status=RiskStatus.NEW,
            title="other",
            event_time=datetime.datetime(2024, 1, 2, tzinfo=datetime.timezone.utc),
            risk_level="high",
            risk_hazard="测试危害",
            risk_guidance="测试指引",
        )
        other_tag = Tag.objects.create(tag_name="other-tag")
        StrategyTag.objects.create(strategy=other_strategy, tag=other_tag)

        result = ListRiskTags().perform_request(
            {"risk_view_type": "all", "scope_type": ScopeType.SCENE, "scope_id": str(self.scene_id)}
        )
        tag_ids = [t.tag_id if hasattr(t, "tag_id") else t["tag_id"] for t in result]
        self.assertIn(tag.tag_id, tag_ids)
        self.assertNotIn(other_tag.tag_id, tag_ids)

    def test_list_risk_strategy_returns_correct_strategies(self):
        """ListRiskStrategy 应返回风险关联的策略"""
        from services.web.risk.resources.risk import ListRiskStrategy
        from services.web.scene.models import Scene

        other_scene = Scene.objects.create(name="other-risk-strategy-scene")
        other_strategy = Strategy.objects.create(strategy_name="other-strategy", risk_level=RiskLevel.LOW.value)
        bind_strategy_to_scene(other_strategy.strategy_id, other_scene.scene_id)
        Risk.objects.create(
            risk_id="risk-other-strategy",
            raw_event_id="raw-other-strategy",
            strategy=other_strategy,
            status=RiskStatus.NEW,
            title="other",
            event_time=datetime.datetime(2024, 1, 2, tzinfo=datetime.timezone.utc),
            risk_level="high",
            risk_hazard="测试危害",
            risk_guidance="测试指引",
        )

        result = ListRiskStrategy().perform_request(
            {"risk_view_type": "all", "scope_type": ScopeType.SCENE, "scope_id": str(self.scene_id)}
        )
        strategy_ids = {s.strategy_id if hasattr(s, "strategy_id") else s["strategy_id"] for s in result}
        self.assertIn(self.strategy.strategy_id, strategy_ids)
        self.assertNotIn(other_strategy.strategy_id, strategy_ids)

    def test_list_risk_strategy_without_view_type_returns_all_strategies(self):
        """未传 risk_view_type 时返回全量策略"""
        from services.web.risk.resources.risk import ListRiskStrategy

        unused_strategy = Strategy.objects.create(strategy_name="unused-strategy", risk_level=RiskLevel.LOW.value)

        result = ListRiskStrategy().perform_request({})

        strategy_ids = {s.strategy_id if hasattr(s, "strategy_id") else s["strategy_id"] for s in result}
        self.assertIn(self.strategy.strategy_id, strategy_ids)
        self.assertIn(unused_strategy.strategy_id, strategy_ids)

    def test_list_risk_scenes_returns_risk_related_scenes(self):
        """ListRiskScenes 应基于当前检索风险关联策略返回所属场景"""
        from services.web.risk.resources.risk import ListRiskScenes
        from services.web.scene.models import Scene

        other_scene = Scene.objects.create(name="other-risk-scene")
        other_strategy = Strategy.objects.create(strategy_name="other-scene-strategy", risk_level=RiskLevel.LOW.value)
        bind_strategy_to_scene(other_strategy.strategy_id, other_scene.scene_id)
        Risk.objects.create(
            risk_id="risk-other-scene",
            raw_event_id="raw-other-scene",
            strategy=other_strategy,
            status=RiskStatus.NEW,
            title="other",
            event_time=datetime.datetime(2024, 1, 2, tzinfo=datetime.timezone.utc),
            risk_level="high",
            risk_hazard="测试危害",
            risk_guidance="测试指引",
        )

        result = ListRiskScenes().perform_request(
            {"risk_view_type": "all", "scope_type": ScopeType.SCENE, "scope_id": str(self.scene_id)}
        )
        scene_ids = {scene.scene_id if hasattr(scene, "scene_id") else scene["scene_id"] for scene in result}

        self.assertIn(self.scene_id, scene_ids)
        self.assertNotIn(other_scene.scene_id, scene_ids)

    def test_list_risk_scenes_returns_queryset(self):
        """ListRiskScenes 应返回 QuerySet，便于资源层保持统一响应序列化"""
        from services.web.risk.resources.risk import ListRiskScenes

        result = ListRiskScenes().perform_request(
            {"risk_view_type": "all", "scope_type": ScopeType.SCENE, "scope_id": str(self.scene_id)}
        )

        self.assertFalse(isinstance(result, list))

    def test_list_risk_scenes_keeps_risk_filter_out_of_scene_query(self):
        """场景列表应先计算策略 ID，避免最终场景查询嵌入风险过滤子查询"""
        from services.web.risk.resources.risk import ListRiskScenes

        self._make_request()
        self.risk.current_operator = [self.username]
        self.risk.save(update_fields=["current_operator"])

        for risk_view_type in ("all", "todo"):
            with self.subTest(risk_view_type=risk_view_type), CaptureQueriesContext(connection) as queries:
                result = list(
                    ListRiskScenes().perform_request(
                        {
                            "risk_view_type": risk_view_type,
                            "event_time__gte": [datetime.datetime(2023, 1, 1, tzinfo=datetime.timezone.utc)],
                            "event_time__lt": [datetime.datetime(2025, 1, 1, tzinfo=datetime.timezone.utc)],
                        }
                    )
                )

            scene_ids = {scene.scene_id for scene in result}
            self.assertIn(self.scene_id, scene_ids)
            scene_queries = [
                query["sql"].lower()
                for query in queries.captured_queries
                if "from" in query["sql"].lower()
                and "scene_scene" in query["sql"].lower()
                and "risk_risk" not in query["sql"].lower()
            ]
            self.assertTrue(scene_queries)
            self.assertNotIn("risk_risk", scene_queries[-1])
            self.assertNotIn("scene_resourcebindingscene", scene_queries[-1])

    def test_list_risk_scenes_without_view_type_reuses_strategy_scope(self):
        """未传 risk_view_type 时沿用 ListRiskStrategy 的全量策略逻辑"""
        from services.web.risk.resources.risk import ListRiskScenes

        result = ListRiskScenes().perform_request({})
        scene_ids = {scene.scene_id if hasattr(scene, "scene_id") else scene["scene_id"] for scene in result}

        self.assertIn(self.scene_id, scene_ids)


class TestListMineAndNoticingRisk(TestCase):
    def setUp(self):
        super().setUp()
        self.factory = APIRequestFactory()
        self.username = "admin"
        self.bkbase_title = "bkbase-title"
        from services.web.scene.models import Scene

        self.scene = Scene.objects.create(name="risk-mine-scene")
        self.scene_id = self.scene.scene_id
        self.scene_ids_patcher = mock.patch(
            "services.web.risk.resources.risk.ScopePermission.get_scene_ids",
            autospec=True,
            return_value=[self.scene_id],
        )
        self.scene_ids_patcher.start()
        self.addCleanup(self.scene_ids_patcher.stop)

        self.iam_filter_patcher = mock.patch(
            "services.web.risk.models.Risk.iam_risk_filter", return_value=Q(), autospec=True
        )
        self.iam_filter_patcher.start()
        self.addCleanup(self.iam_filter_patcher.stop)

        self.strategy = Strategy.objects.create(
            namespace="default",
            strategy_name="single-strategy",
            risk_level=RiskLevel.HIGH.value,
            event_data_field_configs=[{"field_name": "ip", "display_name": "Source IP"}],
        )
        bind_strategy_to_scene(self.strategy.strategy_id, self.scene_id)
        self.addCleanup(lambda: delattr(request_local, "request") if hasattr(request_local, "request") else None)

        self.risk_owned = Risk.objects.create(
            risk_id="risk-owned",
            raw_event_id="raw-owned",
            strategy=self.strategy,
            scene_id=self.scene_id,
            status=RiskStatus.NEW,
            title=self.bkbase_title,
            current_operator=[self.username],
            notice_users=[],
            event_time=datetime.datetime(2024, 1, 1, tzinfo=datetime.timezone.utc),
            risk_level="high",
            risk_hazard="测试危害",
            risk_guidance="测试指引",
        )
        self.risk_noticed = Risk.objects.create(
            risk_id="risk-noticed",
            raw_event_id="raw-noticed",
            strategy=self.strategy,
            scene_id=self.scene_id,
            status=RiskStatus.NEW,
            title=self.bkbase_title,
            current_operator=[],
            notice_users=[self.username],
            event_time=datetime.datetime(2024, 1, 2, tzinfo=datetime.timezone.utc),
            risk_level="high",
            risk_hazard="测试危害",
            risk_guidance="测试指引",
        )
        self.risk_owned_without_permission = Risk.objects.create(
            risk_id="risk-owned-without-permission",
            raw_event_id="raw-owned-without-permission",
            strategy=self.strategy,
            scene_id=self.scene_id,
            status=RiskStatus.NEW,
            title=self.bkbase_title,
            current_operator=[self.username],
            notice_users=[],
            event_time=datetime.datetime(2024, 1, 3, tzinfo=datetime.timezone.utc),
            risk_level="high",
            risk_hazard="测试危害",
            risk_guidance="测试指引",
        )
        self.risk_noticed_without_permission = Risk.objects.create(
            risk_id="risk-noticed-without-permission",
            raw_event_id="raw-noticed-without-permission",
            strategy=self.strategy,
            scene_id=self.scene_id,
            status=RiskStatus.NEW,
            title=self.bkbase_title,
            current_operator=[],
            notice_users=[self.username],
            event_time=datetime.datetime(2024, 1, 4, tzinfo=datetime.timezone.utc),
            risk_level="high",
            risk_hazard="测试危害",
            risk_guidance="测试指引",
        )
        self.risk_operator_permission_but_not_current = Risk.objects.create(
            risk_id="risk-operator-permission-but-not-current",
            raw_event_id="raw-operator-permission-but-not-current",
            strategy=self.strategy,
            scene_id=self.scene_id,
            status=RiskStatus.NEW,
            title=self.bkbase_title,
            current_operator=["other_user"],
            notice_users=[],
            event_time=datetime.datetime(2024, 1, 5, tzinfo=datetime.timezone.utc),
            risk_level="high",
            risk_hazard="测试危害",
            risk_guidance="测试指引",
        )
        self.risk_notice_permission_but_not_noticed = Risk.objects.create(
            risk_id="risk-notice-permission-but-not-noticed",
            raw_event_id="raw-notice-permission-but-not-noticed",
            strategy=self.strategy,
            scene_id=self.scene_id,
            status=RiskStatus.NEW,
            title=self.bkbase_title,
            current_operator=[],
            notice_users=["other_user"],
            event_time=datetime.datetime(2024, 1, 6, tzinfo=datetime.timezone.utc),
            risk_level="high",
            risk_hazard="测试危害",
            risk_guidance="测试指引",
        )

        TicketPermission.objects.bulk_create(
            [
                TicketPermission(
                    risk_id=self.risk_owned.risk_id,
                    action=ActionEnum.LIST_RISK.id,
                    user=self.username,
                    user_type=UserType.OPERATOR,
                ),
                TicketPermission(
                    risk_id=self.risk_noticed.risk_id,
                    action=ActionEnum.LIST_RISK.id,
                    user=self.username,
                    user_type=UserType.NOTICE_USER,
                ),
                TicketPermission(
                    risk_id=self.risk_operator_permission_but_not_current.risk_id,
                    action=ActionEnum.LIST_RISK.id,
                    user=self.username,
                    user_type=UserType.OPERATOR,
                ),
                TicketPermission(
                    risk_id=self.risk_notice_permission_but_not_noticed.risk_id,
                    action=ActionEnum.LIST_RISK.id,
                    user=self.username,
                    user_type=UserType.NOTICE_USER,
                ),
            ]
        )

    def _make_request(self, path: str = "/risks/", query=None):
        query = query or {"page": 1, "page_size": 10}
        django_request = self.factory.get(path, data=query)
        django_request.user = SimpleNamespace(username=self.username, is_authenticated=True)
        request = Request(django_request)
        request.user = django_request.user
        setattr(request_local, "request", request)
        return request

    def _payload(self, **kwargs):
        return {"scope_type": ScopeType.SCENE, "scope_id": str(self.scene_id), **kwargs}

    def test_list_mine_risk(self):
        request = self._make_request()
        response = ListMineRisk().request(self._payload(page=1, page_size=10), _request=request)

        results = response["results"]
        risk_ids = {item["risk_id"] for item in results}
        self.assertIn(self.risk_owned.risk_id, risk_ids)
        self.assertNotIn(self.risk_noticed.risk_id, risk_ids)
        self.assertEqual(response["sql"], [])

    def test_list_mine_risk_filters_permission_by_start_time(self):
        """待办风险按查询开始时间收敛本地权限范围。"""
        fresh_permission_risk = Risk.objects.create(
            risk_id="risk-fresh-permission",
            raw_event_id="raw-fresh-permission",
            strategy=self.strategy,
            scene_id=self.scene_id,
            status=RiskStatus.NEW,
            title=self.bkbase_title,
            current_operator=[self.username],
            notice_users=[],
            event_time=datetime.datetime(2024, 1, 6, tzinfo=datetime.timezone.utc),
            risk_level="high",
            risk_hazard="测试危害",
            risk_guidance="测试指引",
        )
        fresh_permission = TicketPermission.objects.create(
            risk_id=fresh_permission_risk.risk_id,
            action=ActionEnum.LIST_RISK.id,
            user=self.username,
            user_type=UserType.OPERATOR,
        )
        TicketPermission.objects.filter(pk=fresh_permission.pk).update(
            authorized_at=datetime.datetime(2024, 1, 6, tzinfo=datetime.timezone.utc)
        )

        old_permission_risk = Risk.objects.create(
            risk_id="risk-old-permission",
            raw_event_id="raw-old-permission",
            strategy=self.strategy,
            scene_id=self.scene_id,
            status=RiskStatus.NEW,
            title=self.bkbase_title,
            current_operator=[self.username],
            notice_users=[],
            event_time=datetime.datetime(2024, 1, 7, tzinfo=datetime.timezone.utc),
            risk_level="high",
            risk_hazard="测试危害",
            risk_guidance="测试指引",
        )
        old_permission = TicketPermission.objects.create(
            risk_id=old_permission_risk.risk_id,
            action=ActionEnum.LIST_RISK.id,
            user=self.username,
            user_type=UserType.OPERATOR,
        )
        TicketPermission.objects.filter(pk=old_permission.pk).update(
            authorized_at=datetime.datetime(2024, 1, 1, tzinfo=datetime.timezone.utc)
        )

        request = self._make_request()
        response = ListMineRisk().request(
            self._payload(
                page=1,
                page_size=10,
                start_time=datetime.datetime(2024, 1, 5, tzinfo=datetime.timezone.utc).isoformat(),
                end_time=datetime.datetime(2024, 1, 8, tzinfo=datetime.timezone.utc).isoformat(),
            ),
            _request=request,
        )

        risk_ids = {item["risk_id"] for item in response["results"]}
        self.assertIn(fresh_permission_risk.risk_id, risk_ids)
        self.assertNotIn(old_permission_risk.risk_id, risk_ids)

    def test_list_mine_risk_via_bkbase(self):
        request = self._make_request()
        sql_log: List[str] = []

        def fake_query_sync(sql):
            sql_log.append(sql)
            print(sql)
            if "COUNT" in sql.upper():
                return {"list": [{"count": 1}]}
            return {"list": [matched_row(self.risk_owned)]}

        with mock.patch("bk_resource.api.bk_base.query_sync", side_effect=fake_query_sync):
            response = ListMineRisk().request(
                self._payload(
                    page=1,
                    page_size=10,
                    title="bkbase-title",
                    start_time=datetime.datetime(2024, 1, 1, tzinfo=datetime.timezone.utc).isoformat(),
                    end_time=datetime.datetime(2024, 1, 3, tzinfo=datetime.timezone.utc).isoformat(),
                    event_filters=[{"field": "ip", "display_name": "Source IP", "operator": "CONTAINS", "value": ""}],
                ),
                _request=request,
            )

        results = response["results"]
        self.assertEqual([item["risk_id"] for item in results], [self.risk_owned.risk_id])
        self.assertEqual(len(sql_log), 2)
        self.assertEqual(response["sql"], sql_log)
        assert_hive_sql(self, sql_log)

    def test_list_mine_risk_no_perm_check(self):
        """ListMineRisk 不依赖 load_authed_risks，按本地工单权限查询"""
        request = self._make_request()
        with mock.patch.object(Risk, "load_authed_risks", side_effect=AssertionError("should not check IAM")):
            response = ListMineRisk().request(self._payload(page=1, page_size=10), _request=request)
        results = response["results"]
        risk_ids = {item["risk_id"] for item in results}
        self.assertIn(self.risk_owned.risk_id, risk_ids)
        self.assertNotIn(self.risk_noticed.risk_id, risk_ids)
        self.assertNotIn(self.risk_owned_without_permission.risk_id, risk_ids)
        self.assertNotIn(self.risk_operator_permission_but_not_current.risk_id, risk_ids)

    def test_list_noticing_risk_no_perm_check(self):
        """ListNoticingRisk 不依赖 load_authed_risks，按本地工单权限查询"""
        from services.web.risk.resources.risk import ListNoticingRisk

        request = self._make_request()
        with mock.patch.object(Risk, "load_authed_risks", side_effect=AssertionError("should not check IAM")):
            response = ListNoticingRisk().request(self._payload(page=1, page_size=10), _request=request)
        results = response["results"]
        risk_ids = {item["risk_id"] for item in results}
        self.assertIn(self.risk_noticed.risk_id, risk_ids)
        self.assertNotIn(self.risk_owned.risk_id, risk_ids)
        self.assertNotIn(self.risk_noticed_without_permission.risk_id, risk_ids)
        self.assertNotIn(self.risk_notice_permission_but_not_noticed.risk_id, risk_ids)

    def test_list_noticing_risk_filters_permission_by_start_time(self):
        """关注风险按查询开始时间收敛本地权限范围。"""
        from services.web.risk.resources.risk import ListNoticingRisk

        fresh_permission_risk = Risk.objects.create(
            risk_id="risk-fresh-notice-permission",
            raw_event_id="raw-fresh-notice-permission",
            strategy=self.strategy,
            scene_id=self.scene_id,
            status=RiskStatus.NEW,
            title=self.bkbase_title,
            current_operator=[],
            notice_users=[self.username],
            event_time=datetime.datetime(2024, 1, 6, tzinfo=datetime.timezone.utc),
            risk_level="high",
            risk_hazard="测试危害",
            risk_guidance="测试指引",
        )
        fresh_permission = TicketPermission.objects.create(
            risk_id=fresh_permission_risk.risk_id,
            action=ActionEnum.LIST_RISK.id,
            user=self.username,
            user_type=UserType.NOTICE_USER,
        )
        TicketPermission.objects.filter(pk=fresh_permission.pk).update(
            authorized_at=datetime.datetime(2024, 1, 6, tzinfo=datetime.timezone.utc)
        )

        old_permission_risk = Risk.objects.create(
            risk_id="risk-old-notice-permission",
            raw_event_id="raw-old-notice-permission",
            strategy=self.strategy,
            scene_id=self.scene_id,
            status=RiskStatus.NEW,
            title=self.bkbase_title,
            current_operator=[],
            notice_users=[self.username],
            event_time=datetime.datetime(2024, 1, 7, tzinfo=datetime.timezone.utc),
            risk_level="high",
            risk_hazard="测试危害",
            risk_guidance="测试指引",
        )
        old_permission = TicketPermission.objects.create(
            risk_id=old_permission_risk.risk_id,
            action=ActionEnum.LIST_RISK.id,
            user=self.username,
            user_type=UserType.NOTICE_USER,
        )
        TicketPermission.objects.filter(pk=old_permission.pk).update(
            authorized_at=datetime.datetime(2024, 1, 1, tzinfo=datetime.timezone.utc)
        )

        request = self._make_request()
        response = ListNoticingRisk().request(
            self._payload(
                page=1,
                page_size=10,
                start_time=datetime.datetime(2024, 1, 5, tzinfo=datetime.timezone.utc).isoformat(),
                end_time=datetime.datetime(2024, 1, 8, tzinfo=datetime.timezone.utc).isoformat(),
            ),
            _request=request,
        )

        risk_ids = {item["risk_id"] for item in response["results"]}
        self.assertIn(fresh_permission_risk.risk_id, risk_ids)
        self.assertNotIn(old_permission_risk.risk_id, risk_ids)

    def test_list_mine_risk_without_scope(self):
        """个人视图不传 scope 时也应可查询。"""
        request = self._make_request()
        response = ListMineRisk().request({"page": 1, "page_size": 10}, _request=request)
        risk_ids = {item["risk_id"] for item in response["results"]}
        self.assertIn(self.risk_owned.risk_id, risk_ids)
        self.assertNotIn(self.risk_noticed.risk_id, risk_ids)

    def test_list_noticing_risk_without_scope(self):
        """关注视图不传 scope 时也应可查询。"""
        from services.web.risk.resources.risk import ListNoticingRisk

        request = self._make_request()
        response = ListNoticingRisk().request({"page": 1, "page_size": 10}, _request=request)
        risk_ids = {item["risk_id"] for item in response["results"]}
        self.assertIn(self.risk_noticed.risk_id, risk_ids)

    # ──── 排序 ────

    def _create_sort_data(self):
        """创建低风险等级数据用于排序测试，返回 risk_owned_low"""
        strategy_low = Strategy.objects.create(strategy_id=204, strategy_name="S-LOW", risk_level=RiskLevel.LOW)
        bind_strategy_to_scene(strategy_low.strategy_id, self.scene_id)
        risk_owned_low = Risk.objects.create(
            risk_id="risk-owned-low",
            raw_event_id="raw-owned-low",
            strategy=strategy_low,
            scene_id=self.scene_id,
            status=RiskStatus.NEW,
            title=self.bkbase_title,
            current_operator=[self.username],
            notice_users=[self.username],
            event_time=datetime.datetime(2024, 1, 3, tzinfo=datetime.timezone.utc),
            risk_level="low",
            risk_hazard="测试危害",
            risk_guidance="测试指引",
        )
        TicketPermission.objects.create(
            risk_id=risk_owned_low.risk_id,
            action=ActionEnum.LIST_RISK.id,
            user=self.username,
            user_type=UserType.OPERATOR,
        )
        TicketPermission.objects.create(
            risk_id=risk_owned_low.risk_id,
            action=ActionEnum.LIST_RISK.id,
            user=self.username,
            user_type=UserType.NOTICE_USER,
        )
        return risk_owned_low

    def test_list_mine_risk_sort_by_strategy_level_desc(self):
        """待我处理: 按风险等级逆序 HIGH > LOW"""
        risk_owned_low = self._create_sort_data()
        request = self._make_request()
        response = ListMineRisk().request(
            self._payload(page=1, page_size=10, sort=["-risk_level", "-event_time", "-risk_id"]),
            _request=request,
        )
        ids = [r["risk_id"] for r in response["results"]]
        self.assertEqual(ids, [self.risk_owned.risk_id, risk_owned_low.risk_id])

    def test_list_mine_risk_multi_sort_risk_level_desc_event_time_desc_risk_id_desc(self):
        """待我处理: sort=['-risk_level', '-event_time', '-risk_id']"""
        risk_owned_low = self._create_sort_data()
        request = self._make_request()
        response = ListMineRisk().request(
            self._payload(page=1, page_size=10, sort=["-risk_level", "-event_time", "-risk_id"]),
            _request=request,
        )
        ids = [r["risk_id"] for r in response["results"]]
        self.assertEqual(ids[0], self.risk_owned.risk_id)
        self.assertEqual(ids[-1], risk_owned_low.risk_id)

    def test_list_noticing_risk_sort_by_strategy_level_desc(self):
        """我的关注: 按风险等级逆序"""
        from services.web.risk.resources.risk import ListNoticingRisk

        self._create_sort_data()
        request = self._make_request()
        response = ListNoticingRisk().request(
            self._payload(page=1, page_size=10, sort=["-risk_level", "-event_time", "-risk_id"]),
            _request=request,
        )
        ids = [r["risk_id"] for r in response["results"]]
        self.assertEqual(ids[0], self.risk_noticed.risk_id)

    def test_list_noticing_risk_multi_sort_event_time_desc_risk_id_desc(self):
        """我的关注: sort=['-event_time', '-risk_id']"""
        from services.web.risk.resources.risk import ListNoticingRisk

        risk_owned_low = self._create_sort_data()
        request = self._make_request()
        response = ListNoticingRisk().request(
            self._payload(page=1, page_size=10, sort=["-event_time", "-risk_id"]),
            _request=request,
        )
        ids = [r["risk_id"] for r in response["results"]]
        self.assertEqual(ids, [risk_owned_low.risk_id, self.risk_noticed.risk_id])

    # ──── load_risks ────

    def test_list_mine_risk_load_risks_returns_plain_queryset(self):
        """ListMineRisk.load_risks 应返回不带注解的纯净 QuerySet"""
        self._make_request()
        qs = ListMineRisk().load_risks({})
        risk = qs.first()
        self.assertIsNotNone(risk)
        self.assertFalse(hasattr(risk, "event_content_short"))
        self.assertFalse(hasattr(risk, "_has_report"))

    def test_list_noticing_risk_load_risks_returns_plain_queryset(self):
        """ListNoticingRisk.load_risks 应返回不带注解的纯净 QuerySet"""
        from services.web.risk.resources.risk import ListNoticingRisk

        self._make_request()
        qs = ListNoticingRisk().load_risks({})
        risk = qs.first()
        self.assertIsNotNone(risk)
        self.assertFalse(hasattr(risk, "event_content_short"))
        self.assertFalse(hasattr(risk, "_has_report"))


class TestRetrieveRiskDetail(TestCase):
    def setUp(self):
        super().setUp()
        # retrieve_risk 内部会做权限校验，需要 request_local.request
        self.factory = APIRequestFactory()
        django_request = self.factory.get("/risks/", data={"page": 1, "page_size": 10})
        django_request.user = SimpleNamespace(username="admin", is_authenticated=True)
        request = Request(django_request)
        request.user = django_request.user
        setattr(request_local, "request", request)
        self.addCleanup(lambda: delattr(request_local, "request") if hasattr(request_local, "request") else None)
        self.strategy = Strategy.objects.create(
            namespace="default",
            strategy_name="detail-strategy",
            risk_level=RiskLevel.MIDDLE.value,
        )
        self.risk = Risk.objects.create(
            risk_id="risk-detail",
            raw_event_id="raw-detail",
            strategy=self.strategy,
            status=RiskStatus.NEW,
            title="risk-detail-title",
            event_time=datetime.datetime(2024, 1, 1, tzinfo=datetime.timezone.utc),
            event_end_time=datetime.datetime(2024, 1, 2, tzinfo=datetime.timezone.utc),
            risk_level="high",
            risk_hazard="测试危害",
            risk_guidance="测试指引",
        )
        self.lookup = self.enterContext(
            mock.patch("services.web.risk.handlers.manual_event_sync._visible_ids", return_value=set())
        )
        # 保留 Web 请求的权限包装，只隔离外部 IAM 查询，避免后台测试入口跳过这段逻辑。
        self.enterContext(mock.patch("apps.permission.handlers.drf.is_backend", return_value=False))
        self.enterContext(
            mock.patch(
                "iam.iam.IAM.batch_resource_multi_actions_allowed",
                return_value={
                    risk_id: {ActionEnum.EDIT_RISK.id: True, ActionEnum.PROCESS_RISK.id: True}
                    for risk_id in ("risk-detail", "risk-open", "risk-manual-unsynced-status")
                },
            )
        )

    def test_retrieve_risk_returns_unsynced_manual_events(self):
        in_range = ManualEvent.objects.create(
            raw_event_id=self.risk.raw_event_id,
            strategy=self.strategy,
            event_time=self.risk.event_time + datetime.timedelta(hours=1),
            manual_synced=False,
        )
        ManualEvent.objects.create(
            raw_event_id=self.risk.raw_event_id,
            strategy=self.strategy,
            event_time=self.risk.event_time - datetime.timedelta(days=1),
            manual_synced=False,
        )
        ManualEvent.objects.create(
            raw_event_id=self.risk.raw_event_id,
            strategy=self.strategy,
            event_time=self.risk.event_end_time + datetime.timedelta(minutes=1),
            manual_synced=False,
        )
        ManualEvent.objects.create(
            raw_event_id=self.risk.raw_event_id,
            strategy=self.strategy,
            event_time=self.risk.event_time + datetime.timedelta(minutes=30),
            manual_synced=True,
        )

        data = self.resource.risk.retrieve_risk({"risk_id": self.risk.risk_id})

        unsynced_ids = [item["manual_event_id"] for item in data.get("unsynced_events", [])]
        self.assertEqual(unsynced_ids, [in_range.manual_event_id])

    def test_both_writers_wait_for_doris_even_when_es_has_the_event(self):
        event = ManualEvent.objects.create(
            strategy=self.strategy, raw_event_id=self.risk.raw_event_id, event_time=self.risk.event_time
        )
        request = {"risk_id": self.risk.pk}
        with mock.patch("services.web.risk.handlers.event.EventHandler.search_event_es") as es:
            es.return_value = {"results": [{"manual_event_id": event.pk}]}
            for result in (set(), TimeoutError(), set()):
                self.lookup.side_effect = [result, result]
                _sync_manual_event_status()
                pending = self.resource.risk.retrieve_risk(request.copy())["unsynced_events"]
                self.assertEqual([(item["manual_event_id"], item["status"]) for item in pending], [(event.pk, "new")])
                event.refresh_from_db()
                self.assertFalse(event.manual_synced)
            self.lookup.side_effect = [{event.pk}]
            self.assertEqual(self.resource.risk.retrieve_risk(request.copy())["unsynced_events"], [])
            event.refresh_from_db()
            self.assertTrue(event.manual_synced)
            self.lookup.reset_mock()
            _sync_manual_event_status()
            self.assertEqual(self.resource.risk.retrieve_risk(request.copy())["unsynced_events"], [])
            self.lookup.assert_not_called()
            es.assert_not_called()

    def test_overlapping_unknown_scene_must_not_leak_a_pending_event(self):
        Risk.objects.create(
            risk_id="other-scene",
            strategy=self.strategy,
            raw_event_id=self.risk.raw_event_id,
            event_time=self.risk.event_time,
            event_end_time=self.risk.event_time,
            scene_id=None,
        )
        ManualEvent.objects.create(
            strategy=self.strategy, raw_event_id=self.risk.raw_event_id, event_time=self.risk.event_time
        )
        self.assertEqual(self.resource.risk.retrieve_risk({"risk_id": self.risk.pk})["unsynced_events"], [])
        self.lookup.assert_not_called()

    def test_retrieve_risk_returns_strategy_scene_id(self):
        from services.web.scene.models import Scene

        scene = Scene.objects.create(name="risk-detail-scene")
        # 风险场景归属已固化到 Risk.scene_id，直接为风险单设置场景
        self.risk.scene_id = scene.scene_id
        self.risk.save(update_fields=["scene_id"])

        data = self.resource.risk.retrieve_risk({"risk_id": self.risk.risk_id})

        self.assertEqual(data["scene_id"], scene.scene_id)
        self.assertEqual(data["permission"], {ActionEnum.EDIT_RISK.id: True, ActionEnum.PROCESS_RISK.id: True})

    def test_retrieve_risk_without_end_time_returns_later_manual_events(self):
        open_risk = Risk.objects.create(
            risk_id="risk-open",
            raw_event_id="raw-open",
            strategy=self.strategy,
            status=RiskStatus.NEW,
            title="open-risk",
            event_time=datetime.datetime(2024, 2, 1, tzinfo=datetime.timezone.utc),
            event_end_time=None,
            risk_level="high",
            risk_hazard="测试危害",
            risk_guidance="测试指引",
        )
        later_event = ManualEvent.objects.create(
            raw_event_id=open_risk.raw_event_id,
            strategy=self.strategy,
            event_time=open_risk.event_time + datetime.timedelta(hours=2),
            manual_synced=False,
        )
        ManualEvent.objects.create(
            raw_event_id=open_risk.raw_event_id,
            strategy=self.strategy,
            event_time=open_risk.event_time - datetime.timedelta(minutes=10),
            manual_synced=False,
        )

        data = self.resource.risk.retrieve_risk({"risk_id": open_risk.risk_id})
        unsynced_ids = [item["manual_event_id"] for item in data.get("unsynced_events", [])]
        self.assertEqual(unsynced_ids, [later_event.manual_event_id])

    def test_retrieve_risk_marks_manual_unsynced_as_standby(self):
        unsynced_risk = Risk.objects.create(
            risk_id="risk-manual-unsynced-status",
            raw_event_id="raw-manual-unsynced-status",
            strategy=self.strategy,
            status=RiskStatus.NEW,
            title="manual-unsynced-status",
            event_time=datetime.datetime(2024, 1, 3, tzinfo=datetime.timezone.utc),
            manual_synced=False,
            display_status=RiskDisplayStatus.STAND_BY,
            risk_level="high",
            risk_hazard="测试危害",
            risk_guidance="测试指引",
        )

        data = self.resource.risk.retrieve_risk({"risk_id": unsynced_risk.risk_id})
        self.assertEqual(data["status"], "stand_by")

    def test_retrieve_risk_report_generating_when_lock_exists(self):
        """测试报告生成中时 report_generating 返回 True"""
        from django.core.cache import cache

        from services.web.risk.constants import RISK_RENDER_LOCK_KEY

        lock_key = RISK_RENDER_LOCK_KEY.format(risk_id=self.risk.risk_id)
        cache.set(lock_key, "task-uuid", timeout=60)
        try:
            data = self.resource.risk.retrieve_risk({"risk_id": self.risk.risk_id})
            self.assertTrue(data["report_generating"])
        finally:
            cache.delete(lock_key)

    def test_retrieve_risk_report_generating_when_no_lock(self):
        """测试无锁时 report_generating 返回 False"""
        from django.core.cache import cache

        from services.web.risk.constants import RISK_RENDER_LOCK_KEY

        lock_key = RISK_RENDER_LOCK_KEY.format(risk_id=self.risk.risk_id)
        cache.delete(lock_key)

        data = self.resource.risk.retrieve_risk({"risk_id": self.risk.risk_id})
        self.assertFalse(data["report_generating"])


class TestSyncManualRiskStatus(TestCase):
    def setUp(self):
        super().setUp()
        self.strategy = Strategy.objects.create(
            namespace="default",
            strategy_name="sync-manual-risk",
            risk_level=RiskLevel.MIDDLE.value,
        )
        GlobalMetaConfig.set(
            config_key=ASSET_RISK_BKBASE_RT_ID_KEY,
            config_value="bkdata.risk_rt",
            config_level=ConfigLevelChoices.NAMESPACE.value,
            instance_key=settings.DEFAULT_NAMESPACE,
        )
        self.addCleanup(lambda: GlobalMetaConfig.objects.filter(config_key=ASSET_RISK_BKBASE_RT_ID_KEY).delete())

    def test_sync_manual_risk_status_updates_flag(self):
        target = Risk.objects.create(
            risk_id="risk-unsynced",
            raw_event_id="raw-unsynced",
            strategy=self.strategy,
            status=RiskStatus.NEW,
            title="manual-unsynced",
            event_time=datetime.datetime(2024, 1, 1, tzinfo=datetime.timezone.utc),
            manual_synced=False,
            display_status=RiskDisplayStatus.STAND_BY,
            risk_level="high",
            risk_hazard="测试危害",
            risk_guidance="测试指引",
        )
        untouched = Risk.objects.create(
            risk_id="risk-still-unsynced",
            raw_event_id="raw-still-unsynced",
            strategy=self.strategy,
            status=RiskStatus.NEW,
            title="manual-unsynced-2",
            event_time=datetime.datetime(2024, 1, 2, tzinfo=datetime.timezone.utc),
            manual_synced=False,
            display_status=RiskDisplayStatus.STAND_BY,
            risk_level="high",
            risk_hazard="测试危害",
            risk_guidance="测试指引",
        )
        called_sql = {}

        def fake_query_sync(sql):
            called_sql["value"] = sql
            return {"list": [{"risk_id": target.risk_id}]}

        with mock.patch("bk_resource.api.bk_base.query_sync", side_effect=fake_query_sync):
            _sync_manual_risk_status(batch_size=10)

        synced_target = Risk.objects.get(pk=target.pk)
        self.assertTrue(synced_target.manual_synced)
        self.assertEqual(synced_target.display_status, RiskDisplayStatus.STAND_BY)
        still_unsynced = Risk.objects.get(pk=untouched.pk)
        self.assertFalse(still_unsynced.manual_synced)
        self.assertEqual(still_unsynced.display_status, RiskDisplayStatus.STAND_BY)
        self.assertIn(target.risk_id, called_sql.get("value", ""))


class TestSyncManualEventStatus(TestCase):
    def setUp(self):
        super().setUp()
        self.strategy = Strategy.objects.create(
            namespace="default",
            strategy_name="sync-manual-event",
            risk_level=RiskLevel.MIDDLE.value,
        )

        self.cache = self.enterContext(mock.patch("services.web.risk.tasks.cache"))
        self.cache.get.return_value = 0
        self.table = self.enterContext(
            mock.patch("services.web.risk.handlers.event_query.RiskEventDorisQueryService._get_event_table")
        )
        self.table.return_value = "591_events"
        self.query = self.enterContext(mock.patch("services.web.bkbase.query.query_sync"))

    def make_event(self, strategy=None):
        return ManualEvent.objects.create(
            raw_event_id="raw,one",
            strategy=strategy or self.strategy,
            event_time=datetime.datetime(2024, 3, 1, 0, 0, 0, 123000, tzinfo=datetime.timezone.utc),
        )

    @staticmethod
    def hit(event):
        return {
            "manual_event_id": str(event.pk),
            "raw_event_id": event.raw_event_id,
            "strategy_id": str(event.strategy_id),
            "event_ms": "1709251200123",
        }

    def test_duplicate_malformed_and_non_candidate_rows_cannot_confirm_other_events(self):
        first, second = self.make_event(), self.make_event()
        hit = self.hit(first)
        other = self.hit(second)
        self.query.return_value = {
            "list": [
                hit,
                hit,
                {},
                None,
                dict(other, manual_event_id=True),
                dict(other, manual_event_id="invalid"),
                dict(other, event_ms=1709251200124),
                dict(other, strategy_id=-1),
                dict(other, raw_event_id="other"),
                dict(other, manual_event_id=second.pk + 1),
            ]
        }
        _sync_manual_event_status()
        self.query.assert_called_once()
        params = self.query.call_args.kwargs
        self.assertEqual(params["prefer_storage"], "doris")
        self.assertIn("SELECT DISTINCT manual_event_id", params["sql"])
        self.assertIn(f"manual_event_id IN ({first.pk},{second.pk})", params["sql"])
        self.assertIn("thedate IN (", params["sql"])
        self.assertIn("dtEventTimeStamp IN (1709251200123)", params["sql"])
        self.assertNotIn(first.raw_event_id, params["sql"])
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertTrue(first.manual_synced)
        self.assertFalse(second.manual_synced)

    def test_missing_column_or_no_result_keeps_pending(self):
        event = self.make_event()
        for response in (RuntimeError("unknown column"), None, {}, {"list": []}):
            self.query.side_effect = [response]
            _sync_manual_event_status()
            event.refresh_from_db()
            self.assertFalse(event.manual_synced)

    def test_namespaces_are_isolated(self):
        other = Strategy.objects.create(namespace="other", strategy_name="other", risk_level=RiskLevel.MIDDLE.value)
        first, second = self.make_event(), self.make_event(other)
        self.table.side_effect = [RuntimeError("missing RT"), "592_events"]
        self.query.return_value = {"list": [self.hit(first), self.hit(second)]}
        _sync_manual_event_status()
        self.assertEqual(self.table.call_args_list, [mock.call("default"), mock.call("other")])
        self.assertIn("FROM 592_events", self.query.call_args.kwargs["sql"])
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertFalse(first.manual_synced)
        self.assertTrue(second.manual_synced)

    def test_unmatched_first_batch_does_not_block_later_events(self):
        first, second = self.make_event(), self.make_event()
        self.query.return_value = {"list": [self.hit(second)]}
        _sync_manual_event_status(batch_size=1)
        second.refresh_from_db()
        self.assertFalse(second.manual_synced)
        self.assertEqual(self.cache.set.call_args.args[1], first.pk)
        self.cache.get.return_value = first.pk
        _sync_manual_event_status(batch_size=1)
        second.refresh_from_db()
        self.assertTrue(second.manual_synced)
        self.cache.get.return_value = second.pk
        _sync_manual_event_status(batch_size=1)
        self.assertIn(f"manual_event_id IN ({first.pk})", self.query.call_args.kwargs["sql"])


class TestRiskPermissionFilters(TestCase):
    """测试 Risk 模型的三层权限过滤方法"""

    def setUp(self):
        super().setUp()
        factory = APIRequestFactory()
        django_request = factory.get("/risks/")
        django_request.user = SimpleNamespace(username="admin", is_authenticated=True)
        request = Request(django_request)
        request.user = django_request.user
        setattr(request_local, "request", request)
        self.addCleanup(lambda: delattr(request_local, "request") if hasattr(request_local, "request") else None)
        self.strategy = Strategy.objects.create(
            strategy_id=301,
            strategy_name="perm-test-strategy",
            risk_level=RiskLevel.HIGH.value,
        )
        # 风险1：用户通过 TicketPermission 有权限（本地权限）
        self.risk_local = Risk.objects.create(
            risk_id="R-LOCAL",
            title="local-perm-risk",
            strategy=self.strategy,
            status=RiskStatus.NEW,
            event_time=datetime.datetime(2024, 1, 1, tzinfo=datetime.timezone.utc),
            risk_level="high",
            risk_hazard="测试危害",
            risk_guidance="测试指引",
        )
        TicketPermission.objects.create(
            risk_id=self.risk_local.risk_id,
            action=ActionEnum.LIST_RISK.id,
            user="admin",
            user_type=UserType.OPERATOR,
        )
        # 风险2：用户通过 IAM 有权限（无 TicketPermission）
        self.risk_iam = Risk.objects.create(
            risk_id="R-IAM",
            title="iam-perm-risk",
            strategy=self.strategy,
            status=RiskStatus.NEW,
            event_time=datetime.datetime(2024, 1, 2, tzinfo=datetime.timezone.utc),
            risk_level="high",
            risk_hazard="测试危害",
            risk_guidance="测试指引",
        )
        # 风险3：用户无任何权限
        self.risk_none = Risk.objects.create(
            risk_id="R-NONE",
            title="no-perm-risk",
            strategy=self.strategy,
            status=RiskStatus.NEW,
            event_time=datetime.datetime(2024, 1, 3, tzinfo=datetime.timezone.utc),
            risk_level="high",
            risk_hazard="测试危害",
            risk_guidance="测试指引",
        )

    def _mock_iam_policies(self):
        """mock IAM 返回仅包含 R-IAM 的策略"""
        return Q(risk_id="R-IAM")

    @mock.patch("services.web.risk.models.PermissionService")
    def test_iam_risk_filter_only_returns_iam_risks(self, mock_service_cls):
        """iam_risk_filter 应仅返回 IAM 策略匹配的风险"""
        mock_service_cls.return_value.get_risk_filter.return_value = self._mock_iam_policies()

        q = Risk.iam_risk_filter(ActionEnum.LIST_RISK)
        risk_ids = set(Risk.objects.filter(q).values_list("risk_id", flat=True))

        self.assertIn("R-IAM", risk_ids)
        self.assertNotIn("R-LOCAL", risk_ids)
        self.assertNotIn("R-NONE", risk_ids)

    @mock.patch("services.web.risk.models.get_request_username", return_value="request_user")
    @mock.patch("services.web.risk.models.PermissionService")
    def test_iam_risk_filter_uses_explicit_username(self, mock_service_cls, _mock_request_username):
        """显式传入 username 时，应按目标用户查询 IAM 风险范围。"""
        mock_service_cls.return_value.get_risk_filter.return_value = Q(pk__in=[])

        Risk.iam_risk_filter(ActionEnum.LIST_RISK, username="export_user")

        mock_service_cls.assert_called_once_with(username="export_user")

    def test_local_risk_filter_only_returns_ticket_permission_risks(self):
        """local_risk_filter 应仅返回 TicketPermission 中有记录的风险"""
        q = Risk.local_risk_filter()
        risk_ids = set(Risk.objects.filter(q).values_list("risk_id", flat=True))

        self.assertIn("R-LOCAL", risk_ids)
        self.assertNotIn("R-IAM", risk_ids)
        self.assertNotIn("R-NONE", risk_ids)

    def test_local_risk_filter_supports_authorized_at_start(self):
        """local_risk_filter 可按授权时间起点收敛 TicketPermission 范围"""
        permission = TicketPermission.objects.get(
            risk_id=self.risk_local.risk_id,
            action=ActionEnum.LIST_RISK.id,
            user="admin",
            user_type=UserType.OPERATOR,
        )
        TicketPermission.objects.filter(pk=permission.pk).update(
            authorized_at=datetime.datetime(2024, 1, 1, tzinfo=datetime.timezone.utc)
        )

        q = Risk.local_risk_filter(
            user_types=[UserType.OPERATOR],
            authorized_at_start=datetime.datetime(2024, 1, 2, tzinfo=datetime.timezone.utc),
        )
        risk_ids = set(Risk.objects.filter(q).values_list("risk_id", flat=True))

        self.assertNotIn("R-LOCAL", risk_ids)

    def test_ticket_permission_has_user_query_index(self):
        """TicketPermission 应具备按用户查询风险的联合索引"""
        index_fields = [index.fields for index in TicketPermission._meta.indexes]

        self.assertIn(["user", "action", "user_type", "risk_id"], index_fields)
        self.assertIn(["user", "action", "user_type", "authorized_at", "risk_id"], index_fields)

    @mock.patch("services.web.risk.models.PermissionService")
    def test_iam_risk_filter_no_policies_returns_empty(self, mock_service_cls):
        """IAM 无策略时应返回空集"""
        mock_service_cls.return_value.get_risk_filter.return_value = Q(pk__in=[])

        q = Risk.iam_risk_filter(ActionEnum.LIST_RISK)
        risk_ids = list(Risk.objects.filter(q).values_list("risk_id", flat=True))
        self.assertEqual(risk_ids, [])

    def test_annotated_queryset_accepts_external_queryset(self):
        """annotated_queryset 应支持接受外部 QuerySet 并在其上添加注解"""
        base_qs = Risk.objects.filter(risk_id="R-LOCAL")
        annotated_qs = Risk.annotated_queryset(queryset=base_qs)
        risk = annotated_qs.first()
        self.assertIsNotNone(risk)
        self.assertTrue(hasattr(risk, "event_content_short"))
        self.assertTrue(hasattr(risk, "_has_report"))
        self.assertEqual(risk.risk_id, "R-LOCAL")

    def test_annotated_queryset_without_args_unchanged(self):
        """无参调用 annotated_queryset 行为不变"""
        qs = Risk.annotated_queryset()
        risk = qs.first()
        self.assertIsNotNone(risk)
        self.assertTrue(hasattr(risk, "event_content_short"))
        self.assertTrue(hasattr(risk, "_has_report"))

    @mock.patch("services.web.risk.models.PermissionService")
    def test_load_iam_authed_risks_returns_plain_queryset(self, mock_service_cls):
        """load_iam_authed_risks 返回不带注解的纯净 QuerySet"""
        mock_service_cls.return_value.get_risk_filter.return_value = self._mock_iam_policies()

        qs = Risk.load_iam_authed_risks(ActionEnum.LIST_RISK)
        risk = qs.first()
        self.assertFalse(hasattr(risk, "event_content_short"))
        self.assertFalse(hasattr(risk, "_has_report"))

    @mock.patch("services.web.risk.models.PermissionService")
    def test_load_authed_risks_backward_compatible(self, mock_service_cls):
        """load_authed_risks 应保持向后兼容，返回 IAM + TicketPermission 的并集"""
        mock_service_cls.return_value.get_risk_filter.return_value = self._mock_iam_policies()

        qs = Risk.load_authed_risks(ActionEnum.LIST_RISK)
        risk_ids = set(qs.values_list("risk_id", flat=True))

        self.assertIn("R-LOCAL", risk_ids)
        self.assertIn("R-IAM", risk_ids)
        self.assertNotIn("R-NONE", risk_ids)


class TestListProcessedRisk(TestCase):
    """处理历史接口：返回我曾操作过的风险，排除当前处理人包含我的"""

    def setUp(self):
        super().setUp()
        self.factory = APIRequestFactory()
        self.username = "admin"
        self.addCleanup(lambda: delattr(request_local, "request") if hasattr(request_local, "request") else None)
        from services.web.scene.models import Scene

        self.scene = Scene.objects.create(name="risk-processed-scene")
        self.scene_id = self.scene.scene_id
        self.scene_ids_patcher = mock.patch(
            "services.web.risk.resources.risk.ScopePermission.get_scene_ids",
            autospec=True,
            return_value=[self.scene_id],
        )
        self.scene_ids_patcher.start()
        self.addCleanup(self.scene_ids_patcher.stop)
        self.strategy = Strategy.objects.create(
            strategy_id=404,
            strategy_name="processed-strategy",
            risk_level=RiskLevel.HIGH.value,
            event_data_field_configs=[{"field_name": "ip", "display_name": "Source IP"}],
        )
        bind_strategy_to_scene(self.strategy.strategy_id, self.scene_id)
        self.risk_past = Risk.objects.create(
            risk_id="R-PAST",
            title="past-processed",
            strategy=self.strategy,
            scene_id=self.scene_id,
            status=RiskStatus.CLOSED,
            display_status=RiskDisplayStatus.CLOSED,
            event_time=datetime.datetime(2024, 1, 1, tzinfo=datetime.timezone.utc),
            current_operator=[],
            risk_level="high",
            risk_hazard="测试危害",
            risk_guidance="测试指引",
        )
        TicketNode.objects.create(
            risk_id="R-PAST",
            operator=self.username,
            action="CloseRisk",
            timestamp=datetime.datetime(2024, 1, 1, tzinfo=datetime.timezone.utc).timestamp(),
            time="2024-01-01 00:00:00",
        )
        self.risk_current = Risk.objects.create(
            risk_id="R-CURRENT",
            title="current-processing",
            strategy=self.strategy,
            scene_id=self.scene_id,
            status=RiskStatus.AWAIT_PROCESS,
            display_status=RiskDisplayStatus.AWAIT_PROCESS,
            event_time=datetime.datetime(2024, 1, 2, tzinfo=datetime.timezone.utc),
            current_operator=[self.username],
        )
        TicketNode.objects.create(
            risk_id="R-CURRENT",
            operator=self.username,
            action="TransOperator",
            timestamp=datetime.datetime(2024, 1, 2, tzinfo=datetime.timezone.utc).timestamp(),
            time="2024-01-02 00:00:00",
        )
        self.risk_noticed = Risk.objects.create(
            risk_id="R-NOTICED",
            title="noticed-only",
            strategy=self.strategy,
            scene_id=self.scene_id,
            status=RiskStatus.NEW,
            display_status=RiskDisplayStatus.NEW,
            event_time=datetime.datetime(2024, 1, 3, tzinfo=datetime.timezone.utc),
            notice_users=[self.username],
            risk_level="high",
            risk_hazard="测试危害",
            risk_guidance="测试指引",
        )
        self.risk_open = Risk.objects.create(
            risk_id="R-OPEN",
            title="open-past",
            strategy=self.strategy,
            scene_id=self.scene_id,
            status=RiskStatus.NEW,
            display_status=RiskDisplayStatus.NEW,
            event_time=datetime.datetime(2024, 1, 4, tzinfo=datetime.timezone.utc),
            current_operator=["someone_else"],
            risk_level="high",
            risk_hazard="测试危害",
            risk_guidance="测试指引",
        )
        TicketNode.objects.create(
            risk_id="R-OPEN",
            operator=self.username,
            action="TransOperator",
            timestamp=datetime.datetime(2024, 1, 4, tzinfo=datetime.timezone.utc).timestamp(),
            time="2024-01-04 00:00:00",
        )
        self.strategy_low = Strategy.objects.create(
            strategy_id=405,
            strategy_name="processed-strategy-low",
            risk_level=RiskLevel.LOW.value,
        )
        bind_strategy_to_scene(self.strategy_low.strategy_id, self.scene_id)
        self.risk_past_low = Risk.objects.create(
            risk_id="R-PAST-LOW",
            title="past-processed-low",
            strategy=self.strategy_low,
            scene_id=self.scene_id,
            status=RiskStatus.CLOSED,
            display_status=RiskDisplayStatus.CLOSED,
            event_time=datetime.datetime(2024, 1, 5, tzinfo=datetime.timezone.utc),
            current_operator=[],
            risk_level="low",
            risk_hazard="测试危害",
            risk_guidance="测试指引",
        )
        TicketNode.objects.create(
            risk_id="R-PAST-LOW",
            operator=self.username,
            action="CloseRisk",
            timestamp=datetime.datetime(2024, 1, 5, tzinfo=datetime.timezone.utc).timestamp(),
            time="2024-01-05 00:00:00",
        )

    def _make_request(self):
        django_request = self.factory.get("/risks/processed/", data={"page": 1, "page_size": 10})
        django_request.user = SimpleNamespace(username=self.username, is_authenticated=True)
        request = Request(django_request)
        request.user = django_request.user
        setattr(request_local, "request", request)
        return request

    def _payload(self, **kwargs):
        return {"scope_type": ScopeType.SCENE, "scope_id": str(self.scene_id), **kwargs}

    def test_list_processed_risk_returns_past_risks(self):
        from services.web.risk.resources.risk import ListProcessedRisk

        request = self._make_request()
        resp = ListProcessedRisk().request(self._payload(page=1, page_size=10), _request=request)
        risk_ids = {item["risk_id"] for item in resp["results"]}
        self.assertIn("R-PAST", risk_ids)
        self.assertIn("R-OPEN", risk_ids)
        self.assertNotIn("R-CURRENT", risk_ids)
        self.assertNotIn("R-NOTICED", risk_ids)

    def test_list_processed_risk_without_scope(self):
        from services.web.risk.resources.risk import ListProcessedRisk

        request = self._make_request()
        resp = ListProcessedRisk().request({"page": 1, "page_size": 10}, _request=request)
        risk_ids = {item["risk_id"] for item in resp["results"]}
        self.assertIn("R-PAST", risk_ids)
        self.assertIn("R-OPEN", risk_ids)

    def test_list_processed_risk_includes_closed(self):
        from services.web.risk.resources.risk import ListProcessedRisk

        request = self._make_request()
        resp = ListProcessedRisk().request(self._payload(page=1, page_size=10), _request=request)
        statuses = {item["risk_id"]: item["status"] for item in resp["results"]}
        self.assertIn("R-PAST", statuses)
        self.assertEqual(statuses["R-PAST"], RiskDisplayStatus.CLOSED)

    def test_list_processed_risk_with_risk_level_filter(self):
        """筛选参数与 TicketNode 子查询 + exclude 组合正确工作"""
        from services.web.risk.resources.risk import ListProcessedRisk

        request = self._make_request()
        # 只筛选高风险：应返回 R-PAST 和 R-OPEN（高风险），不含 R-PAST-LOW（低风险）
        # 接口要求 risk_level 为字符串，serializer 会按逗号拆成列表
        resp = ListProcessedRisk().request(
            self._payload(page=1, page_size=10, risk_level=RiskLevel.HIGH.value),
            _request=request,
        )
        risk_ids = {item["risk_id"] for item in resp["results"]}
        self.assertIn("R-PAST", risk_ids)
        self.assertIn("R-OPEN", risk_ids)
        self.assertNotIn("R-PAST-LOW", risk_ids)
        self.assertNotIn("R-CURRENT", risk_ids)

        # 只筛选低风险：应只返回 R-PAST-LOW
        resp = ListProcessedRisk().request(
            self._payload(page=1, page_size=10, risk_level=RiskLevel.LOW.value),
            _request=request,
        )
        risk_ids = {item["risk_id"] for item in resp["results"]}
        self.assertEqual(risk_ids, {"R-PAST-LOW"})

    def test_list_processed_risk_load_risks_returns_plain_queryset(self):
        """ListProcessedRisk.load_risks 应返回不带注解的纯净 QuerySet"""
        from services.web.risk.resources.risk import ListProcessedRisk

        self._make_request()
        qs = ListProcessedRisk().load_risks({})
        risk = qs.first()
        self.assertIsNotNone(risk, "setUp 数据应包含已处理的风险")
        self.assertFalse(hasattr(risk, "event_content_short"))
        self.assertFalse(hasattr(risk, "_has_report"))

    def test_list_processed_risk_sort_last_operate_time_desc_risk_id_desc(self):
        """处理历史默认排序: sort=['-last_operate_time', '-risk_id']"""
        from services.web.risk.resources.risk import ListProcessedRisk

        request = self._make_request()
        resp = ListProcessedRisk().request(
            self._payload(page=1, page_size=10, sort=["-last_operate_time", "-risk_id"]),
            _request=request,
        )
        ids = [item["risk_id"] for item in resp["results"]]
        self.assertIn("R-PAST", ids)
        self.assertIn("R-OPEN", ids)
        self.assertNotIn("R-CURRENT", ids)
        self.assertGreaterEqual(len(ids), 2)
        first_risk = Risk.objects.get(risk_id=ids[0])
        second_risk = Risk.objects.get(risk_id=ids[1])
        self.assertGreaterEqual(first_risk.last_operate_time, second_risk.last_operate_time)

    def test_list_processed_risk_via_bkbase(self):
        """ListProcessedRisk 走 BkBase 路径时，SQL 应正确映射 risk_ticketnode 表"""
        from services.web.risk.resources.risk import ListProcessedRisk

        bkbase_table_config = {
            ASSET_RISK_BKBASE_RT_ID_KEY: "bkdata.risk_rt",
            ASSET_STRATEGY_BKBASE_RT_ID_KEY: "bkdata.strategy_rt",
            ASSET_STRATEGY_TAG_BKBASE_RT_ID_KEY: "bkdata.strategy_tag_rt",
            ASSET_TICKET_PERMISSION_BKBASE_RT_ID_KEY: "bkdata.ticket_permission_rt",
            ASSET_TICKET_NODE_BKBASE_RT_ID_KEY: "bkdata.ticket_node_rt",
            DORIS_EVENT_BKBASE_RT_ID_KEY: "bkdata.event_rt",
        }
        for config_key, table_id in bkbase_table_config.items():
            GlobalMetaConfig.set(
                config_key=config_key,
                config_value=table_id,
                config_level=ConfigLevelChoices.NAMESPACE.value,
                instance_key=settings.DEFAULT_NAMESPACE,
            )
        self.addCleanup(lambda: GlobalMetaConfig.objects.filter(config_key__in=bkbase_table_config.keys()).delete())

        sql_log: List[str] = []

        def fake_query_sync(sql):
            sql_log.append(sql)
            if "COUNT" in sql.upper():
                return {"list": [{"count": 1}]}
            return {"list": [matched_row(self.risk_past)]}

        request = self._make_request()
        with mock.patch("bk_resource.api.bk_base.query_sync", side_effect=fake_query_sync):
            resp = ListProcessedRisk().request(
                self._payload(
                    page=1,
                    page_size=10,
                    event_filters=[{"field": "ip", "display_name": "Source IP", "operator": "CONTAINS", "value": ""}],
                ),
                _request=request,
            )

        self.assertEqual(len(sql_log), 2)
        ticket_node_table = f"{bkbase_table_config[ASSET_TICKET_NODE_BKBASE_RT_ID_KEY]}.doris"
        self.assertTrue(
            any(ticket_node_table in sql for sql in sql_log),
            f"BkBase SQL 应包含 ticket_node 映射表 {ticket_node_table}，实际 SQL: {sql_log}",
        )
        risk_table = f"{bkbase_table_config[ASSET_RISK_BKBASE_RT_ID_KEY]}.doris"
        self.assertTrue(any(risk_table in sql for sql in sql_log))
        self.assertEqual(resp["sql"], sql_log)
        assert_hive_sql(self, sql_log)
