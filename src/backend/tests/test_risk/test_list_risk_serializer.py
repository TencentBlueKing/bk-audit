# -*- coding: utf-8 -*-
"""
TencentBlueKing is pleased to support the open source community by making
蓝鲸智云 - 审计中心 (BlueKing - Audit Center) available.
Copyright (C) 2023 THL A29 Limited,
a Tencent company. All rights reserved.
Licensed under the MIT License (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at https://opensource.org/licenses/MIT
Unless required by applicable law or agreed to in writing,
software distributed under the License is distributed on
an "AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND,
either express or implied. See the License for the
specific language governing permissions and limitations under the License.
We undertake not to change the open source license (MIT license) applicable
to the current version of the project delivered to anyone in the future.
"""

import datetime
from textwrap import dedent
from unittest import mock

from django.test import SimpleTestCase
from django.utils import timezone
from sqlglot import exp, parse_one

from services.web.common.constants import ScopeType
from services.web.risk.constants import (
    BkSecPushStatus,
    EventFilterOperator,
    RiskDisplayStatus,
    RiskStatus,
)
from services.web.risk.converter.bkbase import (
    BkBaseFieldResolver,
    BkBaseQueryComponentsBuilder,
    FinalSelectAssembler,
)
from services.web.risk.models import Risk
from services.web.risk.serializers import (
    ListRiskRequestSerializer,
    ListRiskResponseSerializer,
    RiskInfoSerializer,
)
from services.web.strategy_v2.models import Strategy


class TestListRiskResponseSerializer(SimpleTestCase):
    def setUp(self):
        super().setUp()
        # 列表序列化会读取 BKSEC feature；这在 SimpleTestCase 下会触发数据库查询，统一 mock 掉。
        feature_patcher = mock.patch(
            "apps.feature.handlers.FeatureHandler",
            return_value=mock.Mock(check=mock.Mock(return_value=False)),
        )
        feature_patcher.start()
        self.addCleanup(feature_patcher.stop)
        self.strategy = Strategy(strategy_id=1, namespace="test", strategy_name="测试策略")
        self.strategy.prefetched_tags = []

    def create_risk(
        self,
        *,
        risk_id: str,
        event_end_time: datetime.datetime | None,
        display_status: str = RiskDisplayStatus.NEW,
        status: str = RiskStatus.NEW,
        manual_synced: bool = True,
    ) -> Risk:
        risk = Risk(
            risk_id=risk_id,
            raw_event_id=f"raw_{risk_id}",
            strategy=self.strategy,
            event_time=datetime.datetime(2024, 1, 1, 0, 0, 0),
            event_end_time=event_end_time,
            display_status=display_status,
            status=status,
            manual_synced=manual_synced,
        )
        risk.event_content_short = ""
        return risk

    def _expected_output(self, dt: datetime.datetime | None) -> str | None:
        if dt is None:
            return None

        normalized = dt
        if normalized.microsecond > 0:
            normalized = normalized.replace(microsecond=0) + datetime.timedelta(seconds=1)

        if timezone.is_naive(normalized):
            normalized = timezone.make_aware(normalized, timezone.get_current_timezone())

        normalized = timezone.localtime(normalized)

        return normalized.strftime("%Y-%m-%d %H:%M:%S")

    def test_event_end_time_rounds_up_when_microseconds_present(self):
        risk = self.create_risk(
            risk_id="risk_round",
            event_end_time=datetime.datetime(2024, 1, 1, 0, 0, 59, 999999),
        )

        serialized = ListRiskResponseSerializer(instance=risk).data
        expected = self._expected_output(datetime.datetime(2024, 1, 1, 0, 0, 59, 999999))
        self.assertEqual(serialized["event_end_time"], expected)

    def test_event_end_time_keeps_original_when_already_rounded(self):
        risk = self.create_risk(
            risk_id="risk_exact",
            event_end_time=datetime.datetime(2024, 1, 1, 0, 0, 59),
        )

        serialized = ListRiskResponseSerializer(instance=risk).data

        expected = self._expected_output(datetime.datetime(2024, 1, 1, 0, 0, 59))
        self.assertEqual(serialized["event_end_time"], expected)

    def test_event_end_time_none_returns_none(self):
        risk = self.create_risk(risk_id="risk_none", event_end_time=None)

        serialized = ListRiskResponseSerializer(instance=risk).data

        self.assertIsNone(serialized["event_end_time"])

    def test_event_end_time_timezone_conversion_preserves_round_up(self):
        aware_end_time = datetime.datetime(2024, 1, 1, 0, 0, 59, 999999, tzinfo=datetime.timezone.utc)
        risk = self.create_risk(risk_id="risk_tz", event_end_time=aware_end_time)

        serialized = ListRiskResponseSerializer(instance=risk).data

        expected = self._expected_output(aware_end_time)
        self.assertEqual(serialized["event_end_time"], expected)

    def test_event_data_prefers_filtered_event_data(self):
        risk = self.create_risk(risk_id="risk_data", event_end_time=None)
        risk.event_data = {"from": "model"}
        risk.filtered_event_data = {"from": "filtered"}

        serialized = ListRiskResponseSerializer(instance=risk).data

        self.assertEqual(serialized["event_data"], {"from": "filtered"})

    # ---- display_status → status 映射测试 ----

    def test_status_field_uses_display_status_value(self):
        """正常映射：序列化后 status 字段取自 display_status"""
        risk = self.create_risk(
            risk_id="risk_ds_normal",
            event_end_time=None,
            display_status=RiskDisplayStatus.PROCESSING,
            status=RiskStatus.AWAIT_PROCESS,
        )

        serialized = ListRiskResponseSerializer(instance=risk).data

        # status 应为 display_status 的值，而非原始 status
        self.assertEqual(serialized["status"], RiskDisplayStatus.PROCESSING.value)
        # display_status 字段应被 pop 掉，不暴露给前端
        self.assertNotIn("display_status", serialized)

    def test_status_field_shows_stand_by_when_manual_unsynced(self):
        """manual_synced=False 时 display_status 已持久化为 STAND_BY，直接映射"""
        risk = self.create_risk(
            risk_id="risk_ds_standby",
            event_end_time=None,
            display_status=RiskDisplayStatus.STAND_BY,
            status=RiskStatus.NEW,
            manual_synced=False,
        )

        serialized = ListRiskResponseSerializer(instance=risk).data

        self.assertEqual(serialized["status"], RiskDisplayStatus.STAND_BY.value)
        self.assertNotIn("display_status", serialized)

    def test_status_field_maps_all_display_status_values(self):
        """验证所有 RiskDisplayStatus 枚举值都能正确映射"""
        for ds in RiskDisplayStatus:
            risk = self.create_risk(
                risk_id=f"risk_ds_{ds.value}",
                event_end_time=None,
                display_status=ds,
            )
            serialized = ListRiskResponseSerializer(instance=risk).data
            self.assertEqual(
                serialized["status"],
                ds.value,
                f"display_status={ds.value} 应映射为 status={ds.value}",
            )
            self.assertNotIn("display_status", serialized)

    def test_risk_info_serializer_status_uses_display_status(self):
        """RiskInfoSerializer.status 字段 source 指向 display_status"""
        self.assertEqual(RiskInfoSerializer().fields["status"].source, "display_status")

    def test_risk_info_serializer_excludes_display_status(self):
        """RiskInfoSerializer 不暴露 display_status 字段"""
        self.assertNotIn("display_status", RiskInfoSerializer().fields)


class TestListRiskRequestSerializer(SimpleTestCase):
    @staticmethod
    def _scope_data(data: dict) -> dict:
        return {"scope_type": ScopeType.CROSS_SCENE, **data}

    def test_event_data_order_requires_matching_filter(self):
        serializer = ListRiskRequestSerializer(
            data=self._scope_data(
                {
                    "sort": ["event_data.ip"],
                    "event_filters": [
                        {
                            "field": "other",
                            "display_name": "其他",
                            "operator": EventFilterOperator.EQUAL.value,
                            "value": "x",
                        }
                    ],
                }
            )
        )

        self.assertFalse(serializer.is_valid())
        error_text = str(serializer.errors)
        self.assertIn("关联事件字段排序需在筛选条件中包含字段", error_text)

    def test_event_data_order_passes_with_matching_filter(self):
        serializer = ListRiskRequestSerializer(
            data=self._scope_data(
                {
                    "sort": ["-event_data.ip"],
                    "event_filters": [
                        {
                            "field": "ip",
                            "display_name": "IP",
                            "operator": EventFilterOperator.EQUAL.value,
                            "value": "1.1.1.1",
                        }
                    ],
                }
            )
        )

        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(serializer.validated_data["order_fields"], ["-event_data.ip"])

    # ---- event_time 值格式校验（字符串时间列禁止数字时间戳混合比较）----

    def test_event_time_accepts_datetime_string(self):
        serializer = ListRiskRequestSerializer(
            data=self._scope_data(
                {
                    "event_filters": [
                        {
                            "field": "event_time",
                            "display_name": "事件时间(event_time)",
                            "operator": EventFilterOperator.GREATER_THAN.value,
                            "value": "2026-08-06 10:00:00",
                        }
                    ],
                }
            )
        )

        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_event_time_rejects_numeric_timestamp(self):
        """event_time 是字符串时间列：数字时间戳会产生混合类型比较（Doris 隐式转换 → 静默筛错），必须 400"""
        serializer = ListRiskRequestSerializer(
            data=self._scope_data(
                {
                    "event_filters": [
                        {
                            "field": "event_time",
                            "display_name": "事件时间(event_time)",
                            "operator": EventFilterOperator.GREATER_THAN.value,
                            "value": 1700000000,
                        }
                    ],
                }
            )
        )

        self.assertFalse(serializer.is_valid())
        error_text = str(serializer.errors)
        self.assertIn("YYYY-MM-DD HH:mm:ss", error_text)

    def test_event_time_rejects_invalid_string_format(self):
        serializer = ListRiskRequestSerializer(
            data=self._scope_data(
                {
                    "event_filters": [
                        {
                            "field": "event_time",
                            "display_name": "事件时间(event_time)",
                            "operator": EventFilterOperator.GREATER_THAN.value,
                            "value": "1700000000",
                        }
                    ],
                }
            )
        )

        self.assertFalse(serializer.is_valid())
        self.assertIn("YYYY-MM-DD HH:mm:ss", str(serializer.errors))

    # ---- status → display_status 映射测试 ----

    def test_status_mapped_to_display_status_in_validated_data(self):
        """传入 status 后，validate 应将其重命名为 display_status"""
        serializer = ListRiskRequestSerializer(data=self._scope_data({"status": "closed"}))

        self.assertTrue(serializer.is_valid(), serializer.errors)
        validated = serializer.validated_data
        self.assertIn("display_status", validated)
        self.assertEqual(validated["display_status"], ["closed"])
        # 原始 status 键应被移除
        self.assertNotIn("status", validated)

    def test_empty_status_not_mapped_to_display_status(self):
        """传入空字符串 status 时，display_status 不应出现在 validated_data 中"""
        serializer = ListRiskRequestSerializer(data=self._scope_data({"status": ""}))

        self.assertTrue(serializer.is_valid(), serializer.errors)
        validated = serializer.validated_data
        self.assertNotIn("display_status", validated)
        # 空字符串经过 split(",") + filter 后变为空列表，status 键仍保留
        self.assertEqual(validated.get("status", []), [])

    def test_multiple_status_values_mapped_to_display_status(self):
        """传入多个 status 值（逗号分隔），应正确拆分映射到 display_status"""
        serializer = ListRiskRequestSerializer(data=self._scope_data({"status": "closed,processing,await_deal"}))

        self.assertTrue(serializer.is_valid(), serializer.errors)
        validated = serializer.validated_data
        self.assertIn("display_status", validated)
        self.assertEqual(validated["display_status"], ["closed", "processing", "await_deal"])
        self.assertNotIn("status", validated)

    def test_scope_is_optional(self):
        """风险列表接口应支持不传 scope。"""
        serializer = ListRiskRequestSerializer(data={"status": "closed"})

        self.assertTrue(serializer.is_valid(), serializer.errors)
        validated = serializer.validated_data
        self.assertNotIn("scope_type", validated)
        self.assertNotIn("scope_id", validated)

    def test_scope_id_requires_scope_type(self):
        """仅传 scope_id 时应校验失败。"""
        serializer = ListRiskRequestSerializer(data={"scope_id": "2"})

        self.assertFalse(serializer.is_valid())
        self.assertIn("scope_type", serializer.errors)


class TestBkBaseEventOrdering(SimpleTestCase):
    def _build_final_query(self, order_field: str, operator: str, value: str):
        order_fields = [order_field] if order_field else []
        resolver = BkBaseFieldResolver(
            order_fields=order_fields,
            event_filters=[
                {
                    "field": "latency",
                    "display_name": "Latency",
                    "operator": operator,
                    "value": value,
                }
            ],
            duplicate_field_map={},
        )
        base_expression = exp.select(
            exp.column("risk_id", table="risk"),
            exp.column("strategy_id", table="risk"),
            exp.column("raw_event_id", table="risk"),
            exp.column("event_time", table="risk"),
            exp.column("event_end_time", table="risk"),
            exp.column("event_time_timestamp", table="risk"),
            exp.column("event_end_time_timestamp", table="risk"),
        ).from_("risk")
        components_builder = BkBaseQueryComponentsBuilder(
            resolver=resolver,
            duplicate_field_map={},
            thedate_range=None,
            table_name="risk_event",
        )
        components = components_builder.build(base_expression)
        assembler = FinalSelectAssembler(resolver)
        data_query = assembler.assemble_data_query(
            components.base_query,
            components.matched_event,
            order_fields=order_fields,
            limit=0,
            offset=0,
        )
        return resolver, data_query

    def _extract_order_alias(self, select_expression: exp.Select) -> exp.Alias:
        for node in select_expression.walk():
            if isinstance(node, exp.Alias) and node.alias_or_name == "__order_event_field":
                return node
        raise AssertionError("order field alias not found")

    def _build_count_and_data_query(
        self,
        *,
        event_filters,
        order_fields=None,
        duplicate_field_map=None,
        limit=20,
        offset=0,
    ):
        order_fields = order_fields or []
        resolver = BkBaseFieldResolver(
            order_fields=order_fields,
            event_filters=event_filters,
            duplicate_field_map=duplicate_field_map or {},
        )
        base_expression = exp.select(
            exp.column("risk_id", table="risk"),
            exp.column("strategy_id", table="risk"),
            exp.column("raw_event_id", table="risk"),
            exp.column("event_time", table="risk"),
            exp.column("event_end_time", table="risk"),
            exp.column("last_operate_time", table="risk"),
        ).from_("risk")
        components = BkBaseQueryComponentsBuilder(
            resolver=resolver,
            duplicate_field_map=duplicate_field_map or {},
            thedate_range=None,
            table_name="risk_event",
        ).build(base_expression)
        assembler = FinalSelectAssembler(resolver)
        count_query = assembler.assemble_count_query(components.base_query, components.matched_event)
        data_query = assembler.assemble_data_query(
            components.base_query,
            components.matched_event,
            order_fields=order_fields,
            limit=limit,
            offset=offset,
        )
        return count_query, data_query

    @staticmethod
    def _normalize_sql(sql: str) -> str:
        return " ".join(dedent(sql).replace("`", "").split())

    def _assert_sql(self, query: exp.Expression, expected: str) -> None:
        actual_pretty = query.sql(dialect="mysql", pretty=True)
        actual = self._canonical_sql(query.sql(dialect="mysql"))
        expected_sql = self._canonical_sql(expected)
        self.assertEqual(actual, expected_sql, msg=f"\nactual SQL:\n{actual_pretty}")

    @classmethod
    def _canonical_sql(cls, sql: str) -> str:
        parsed = parse_one(cls._normalize_sql(sql), read="mysql")
        return cls._normalize_sql(parsed.sql(dialect="mysql"))

    @staticmethod
    def _risk_subquery_sql() -> str:
        return """
        (
          SELECT
            risk.risk_id,
            risk.strategy_id,
            risk.raw_event_id,
            risk.event_time,
            risk.event_end_time,
            risk.last_operate_time
          FROM risk
        ) AS base_query
        """

    @staticmethod
    def _default_event_partition_sql() -> str:
        return """
        PARTITION BY matched_event_src_filtered.strategy_id,
          COALESCE(
            matched_event_src_filtered.raw_event_id,
            CAST(matched_event_src_filtered.dteventtimestamp AS CHAR)
          )
        """

    @staticmethod
    def _duplicate_event_partition_sql() -> str:
        return """
        PARTITION BY matched_event_src_filtered.strategy_id,
          CASE
            WHEN matched_event_src_filtered.strategy_id = 1001
            THEN CONCAT_WS(
              '||',
              COALESCE(CAST(JSON_EXTRACT_STRING(matched_event_src_filtered.event_data, '$.user_id') AS CHAR), ''),
              COALESCE(CAST(JSON_EXTRACT_STRING(matched_event_src_filtered.event_data, '$.group_name') AS CHAR), '')
            )
            ELSE COALESCE(
              matched_event_src_filtered.raw_event_id,
              CAST(matched_event_src_filtered.dteventtimestamp AS CHAR)
            )
          END
        """

    @classmethod
    def _matched_event_join_sql(cls, *, where_sql: str, partition_sql: str) -> str:
        return f"""
        INNER JOIN (
          SELECT
            matched_event_src_ranked.strategy_id,
            matched_event_src_ranked.raw_event_id,
            matched_event_src_ranked.event_data,
            matched_event_src_ranked.dteventtimestamp
          FROM (
            SELECT
              matched_event_src_filtered.strategy_id,
              matched_event_src_filtered.raw_event_id,
              matched_event_src_filtered.event_data,
              matched_event_src_filtered.dteventtimestamp,
              ROW_NUMBER() OVER (
                {partition_sql}
                ORDER BY matched_event_src_filtered.dteventtimestamp DESC,
                  matched_event_src_filtered.raw_event_id DESC
              ) AS _row_number
            FROM (
              SELECT
                matched_event_src.strategy_id,
                matched_event_src.raw_event_id,
                matched_event_src.event_data,
                matched_event_src.dteventtimestamp
              FROM risk_event AS matched_event_src
              WHERE {where_sql}
            ) AS matched_event_src_filtered
          ) AS matched_event_src_ranked
          WHERE matched_event_src_ranked._row_number = 1
        ) AS matched_event
          ON (
            (
              matched_event.strategy_id = base_query.strategy_id
              AND matched_event.raw_event_id = base_query.raw_event_id
            )
            AND matched_event.dteventtimestamp >= UNIX_TIMESTAMP(base_query.event_time) * 1000
          )
          AND matched_event.dteventtimestamp < UNIX_TIMESTAMP(base_query.event_end_time + INTERVAL 1 SECOND) * 1000
        """

    @classmethod
    def _expected_join_count_sql(cls, *, where_sql: str, partition_sql: str) -> str:
        return f"""
        SELECT COUNT(*) AS count
        FROM (
          SELECT DISTINCT base_query.risk_id
          FROM {cls._risk_subquery_sql()}
          {cls._matched_event_join_sql(where_sql=where_sql, partition_sql=partition_sql)}
        ) AS risk_count
        LIMIT 1
        """

    @classmethod
    def _expected_join_data_sql(
        cls,
        *,
        where_sql: str,
        partition_sql: str,
        risk_window_sql: str,
        select_extras_sql: str = "",
        outer_order_sql: str = "",
        limit_sql: str = "LIMIT 20",
    ) -> str:
        extras = f", {select_extras_sql}" if select_extras_sql else ""
        outer_order = f" ORDER BY {outer_order_sql}" if outer_order_sql else ""
        return f"""
        SELECT *
        FROM (
          SELECT
            base_query.*,
            matched_event.event_data AS __matched_event_data,
            matched_event.dteventtimestamp AS dteventtimestamp{extras},
            ROW_NUMBER() OVER ({risk_window_sql}) AS _risk_row_number
          FROM {cls._risk_subquery_sql()}
          {cls._matched_event_join_sql(where_sql=where_sql, partition_sql=partition_sql)}
        ) AS ranked_risk
        WHERE ranked_risk._risk_row_number = 1
        {outer_order}
        {limit_sql}
        """

    def test_numeric_filters_cast_order_field(self):
        resolver, select_expr = self._build_final_query(
            order_field="-event_data.latency",
            operator=EventFilterOperator.GREATER_THAN.value,
            value="1.5",
        )
        order_alias = self._extract_order_alias(select_expr)
        self.assertTrue(resolver.event_order_requires_numeric_cast())
        self.assertIsInstance(order_alias.this, exp.Cast)
        cast_to = order_alias.this.args.get("to")
        self.assertIsNotNone(cast_to)
        self.assertEqual(cast_to.sql(dialect="mysql"), "DOUBLE")

    def test_non_numeric_filters_keep_string_order(self):
        resolver, select_expr = self._build_final_query(
            order_field="event_data.latency",
            operator=EventFilterOperator.EQUAL.value,
            value="slow",
        )
        order_alias = self._extract_order_alias(select_expr)
        self.assertFalse(resolver.event_order_requires_numeric_cast())
        self.assertFalse(isinstance(order_alias.this, exp.Cast))
        self.assertIn("JSON_EXTRACT_STRING", order_alias.this.sql(dialect="mysql"))

    def test_join_uses_datetime_columns_for_range(self):
        _resolver, select_expr = self._build_final_query(
            order_field="event_data.latency",
            operator=EventFilterOperator.EQUAL.value,
            value="slow",
        )
        sql_text = select_expr.sql(dialect="mysql")
        self.assertIn("UNIX_TIMESTAMP", sql_text)
        self.assertIn("base_query.event_time", sql_text)
        self.assertIn("base_query.event_end_time", sql_text)

    def test_matched_event_subquery_uses_row_number_for_latest_event(self):
        resolver = BkBaseFieldResolver(
            order_fields=[],
            event_filters=[
                {
                    "field": "latency",
                    "display_name": "Latency",
                    "operator": EventFilterOperator.EQUAL.value,
                    "value": "1",
                }
            ],
            duplicate_field_map={},
        )
        base_expression = exp.select(
            exp.column("risk_id", table="risk"),
            exp.column("strategy_id", table="risk"),
            exp.column("raw_event_id", table="risk"),
            exp.column("event_time", table="risk"),
            exp.column("event_end_time", table="risk"),
            exp.column("event_time_timestamp", table="risk"),
            exp.column("event_end_time_timestamp", table="risk"),
        ).from_("risk")
        components_builder = BkBaseQueryComponentsBuilder(
            resolver=resolver,
            duplicate_field_map={},
            thedate_range=None,
            table_name="risk_event",
        )
        components = components_builder.build(base_expression)
        matched_sql = components.matched_event.sql(dialect="mysql")
        self.assertIn("ROW_NUMBER()", matched_sql)
        self.assertIn("_row_number", matched_sql)
        self.assertIn("= 1", matched_sql)

    def test_without_event_filters_skips_event_join(self):
        resolver = BkBaseFieldResolver(
            order_fields=[],
            event_filters=[],
            duplicate_field_map={},
        )
        base_expression = exp.select(
            exp.column("risk_id", table="risk"),
            exp.column("strategy_id", table="risk"),
            exp.column("raw_event_id", table="risk"),
            exp.column("event_time", table="risk"),
            exp.column("event_end_time", table="risk"),
        ).from_("risk")
        components_builder = BkBaseQueryComponentsBuilder(
            resolver=resolver,
            duplicate_field_map={},
            thedate_range=None,
            table_name="risk_event",
        )
        components = components_builder.build(base_expression)
        self.assertIsNone(components.matched_event)

    def test_count_query_distincts_risk_id_after_event_join(self):
        """JOIN 事件后 count 应按 risk_id 去重，避免把同一风险的多条匹配事件算进 total。"""
        event_filters = [
            {
                "field": "latency",
                "display_name": "Latency",
                "operator": EventFilterOperator.EQUAL.value,
                "value": "1",
            }
        ]
        count_query, _ = self._build_count_and_data_query(event_filters=event_filters)
        self._assert_sql(
            count_query,
            self._expected_join_count_sql(
                where_sql="JSON_EXTRACT_STRING(matched_event_src.event_data, '$.latency') = '1'",
                partition_sql=self._default_event_partition_sql(),
            ),
        )

    def test_count_query_without_event_join_keeps_row_count(self):
        """无事件 JOIN 时 count / data 都不走风险去重。"""
        count_query, data_query = self._build_count_and_data_query(
            event_filters=[],
            order_fields=["-last_operate_time", "-risk_id"],
        )
        self._assert_sql(
            count_query,
            f"""
            SELECT COUNT(*) AS count
            FROM (
              SELECT 1 AS __dummy
              FROM {self._risk_subquery_sql()}
            ) AS risk_count
            LIMIT 1
            """,
        )
        self._assert_sql(
            data_query,
            f"""
            SELECT *
            FROM {self._risk_subquery_sql()}
            ORDER BY base_query.last_operate_time DESC, base_query.risk_id DESC
            LIMIT 20
            """,
        )

    def test_data_query_dedupes_by_risk_id_before_limit(self):
        """分页 LIMIT 必须作用在按 risk_id 去重之后，否则首页会被同一风险占满。"""
        event_filters = [
            {
                "field": "dept",
                "display_name": "Dept",
                "operator": EventFilterOperator.CONTAINS.value,
                "value": "ops-dept",
            }
        ]
        count_query, data_query = self._build_count_and_data_query(
            event_filters=event_filters,
            order_fields=["-last_operate_time", "-risk_id"],
            duplicate_field_map={1001: {"data": ["user_id", "group_name"]}},
            limit=20,
            offset=0,
        )
        where_sql = "JSON_EXTRACT_STRING(matched_event_src.event_data, '$.dept') LIKE '%ops-dept%'"
        partition_sql = self._duplicate_event_partition_sql()
        self._assert_sql(
            count_query,
            self._expected_join_count_sql(where_sql=where_sql, partition_sql=partition_sql),
        )
        self._assert_sql(
            data_query,
            self._expected_join_data_sql(
                where_sql=where_sql,
                partition_sql=partition_sql,
                risk_window_sql=(
                    "PARTITION BY base_query.risk_id "
                    "ORDER BY base_query.last_operate_time DESC, base_query.risk_id DESC, "
                    "matched_event.dteventtimestamp DESC"
                ),
                outer_order_sql="ranked_risk.last_operate_time DESC, ranked_risk.risk_id DESC",
                limit_sql="LIMIT 20",
            ),
        )

    def test_data_query_applies_offset_after_risk_dedupe(self):
        """第二页 OFFSET 必须作用在按 risk_id 去重之后。"""
        event_filters = [
            {
                "field": "dept",
                "display_name": "Dept",
                "operator": EventFilterOperator.CONTAINS.value,
                "value": "ops-dept",
            }
        ]
        _, data_query = self._build_count_and_data_query(
            event_filters=event_filters,
            order_fields=["-last_operate_time", "-risk_id"],
            limit=20,
            offset=20,
        )
        self._assert_sql(
            data_query,
            self._expected_join_data_sql(
                where_sql="JSON_EXTRACT_STRING(matched_event_src.event_data, '$.dept') LIKE '%ops-dept%'",
                partition_sql=self._default_event_partition_sql(),
                risk_window_sql=(
                    "PARTITION BY base_query.risk_id "
                    "ORDER BY base_query.last_operate_time DESC, base_query.risk_id DESC, "
                    "matched_event.dteventtimestamp DESC"
                ),
                outer_order_sql="ranked_risk.last_operate_time DESC, ranked_risk.risk_id DESC",
                limit_sql="LIMIT 20 OFFSET 20",
            ),
        )

    def test_data_query_dedupes_without_order_fields(self):
        """未指定排序时，LIMIT 前仍须按 risk_id 去重。"""
        event_filters = [
            {
                "field": "latency",
                "display_name": "Latency",
                "operator": EventFilterOperator.EQUAL.value,
                "value": "1",
            }
        ]
        _, data_query = self._build_count_and_data_query(
            event_filters=event_filters,
            order_fields=[],
            limit=10,
        )
        self._assert_sql(
            data_query,
            self._expected_join_data_sql(
                where_sql="JSON_EXTRACT_STRING(matched_event_src.event_data, '$.latency') = '1'",
                partition_sql=self._default_event_partition_sql(),
                risk_window_sql="PARTITION BY base_query.risk_id ORDER BY matched_event.dteventtimestamp DESC",
                limit_sql="LIMIT 10",
            ),
        )

    def test_window_order_uses_json_extract_not_select_alias(self):
        """窗口 ORDER BY 与 SELECT 别名同层，必须用 JSON_EXTRACT 而不能引用 __order_event_field。"""
        _, data_query = self._build_count_and_data_query(
            event_filters=[
                {
                    "field": "latency",
                    "display_name": "Latency",
                    "operator": EventFilterOperator.EQUAL.value,
                    "value": "slow",
                }
            ],
            order_fields=["-event_data.latency"],
            limit=0,
            offset=0,
        )
        self._assert_sql(
            data_query,
            self._expected_join_data_sql(
                where_sql="JSON_EXTRACT_STRING(matched_event_src.event_data, '$.latency') = 'slow'",
                partition_sql=self._default_event_partition_sql(),
                select_extras_sql="JSON_EXTRACT_STRING(matched_event.event_data, '$.latency') AS __order_event_field",
                risk_window_sql=(
                    "PARTITION BY base_query.risk_id "
                    "ORDER BY JSON_EXTRACT_STRING(matched_event.event_data, '$.latency') DESC, "
                    "matched_event.dteventtimestamp DESC"
                ),
                outer_order_sql="ranked_risk.__order_event_field DESC, ranked_risk.dteventtimestamp DESC",
                limit_sql="",
            ),
        )


class TestListRiskRequestSerializerHasReport(SimpleTestCase):
    """ListRiskRequestSerializer has_report 字段验证"""

    @staticmethod
    def _scope_data(data: dict) -> dict:
        return {"scope_type": ScopeType.CROSS_SCENE, **data}

    def test_has_report_true_is_valid(self):
        """传入 has_report=True 时序列化器合法"""
        serializer = ListRiskRequestSerializer(data=self._scope_data({"has_report": True}))
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertIs(serializer.validated_data["has_report"], True)

    def test_has_report_false_is_valid(self):
        """传入 has_report=False 时序列化器合法，且值保留为 False"""
        serializer = ListRiskRequestSerializer(data=self._scope_data({"has_report": False}))
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertIs(serializer.validated_data["has_report"], False)

    def test_has_report_null_is_valid(self):
        """传入 has_report=null 时序列化器合法（allow_null=True）"""
        serializer = ListRiskRequestSerializer(data=self._scope_data({"has_report": None}))
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertIsNone(serializer.validated_data["has_report"])

    def test_has_report_not_provided_is_valid(self):
        """不传 has_report 时序列化器合法，validated_data 中不含该键"""
        serializer = ListRiskRequestSerializer(data=self._scope_data({}))
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertNotIn("has_report", serializer.validated_data)

    def test_has_report_not_split_by_comma_logic(self):
        """has_report 不被通用逗号分割逻辑处理，布尔值保持原样"""
        serializer = ListRiskRequestSerializer(data=self._scope_data({"has_report": True}))
        self.assertTrue(serializer.is_valid(), serializer.errors)
        # 确认 validated_data 中 has_report 是布尔值，而非列表
        self.assertIsInstance(serializer.validated_data["has_report"], bool)


class TestEventFilterBasicColumnMode(SimpleTestCase):
    """基本信息字段（列模式）筛选：白名单解析与 SQL 生成"""

    def _resolver(self, event_filters):
        return BkBaseFieldResolver(
            order_fields=[],
            event_filters=event_filters,
            duplicate_field_map={},
        )

    def test_basic_field_resolves_to_column(self):
        """field=operator 应命中白名单，column=operator，json_path 为空"""
        resolver = self._resolver(
            [
                {
                    "field": "operator",
                    "display_name": "责任人",
                    "operator": EventFilterOperator.EQUAL.value,
                    "value": "xxx",
                }
            ]
        )
        spec = resolver.event_filters[0]
        self.assertEqual(spec.column, "operator")
        self.assertEqual(spec.json_path, "")
        self.assertFalse(spec.requires_numeric)

    def test_event_data_field_keeps_json_path(self):
        """field=event_data.ip 不应命中白名单，column=None，json_path=$.ip（回归）"""
        resolver = self._resolver(
            [
                {
                    "field": "event_data.ip",
                    "display_name": "IP",
                    "operator": EventFilterOperator.EQUAL.value,
                    "value": "1.1.1.1",
                }
            ]
        )
        spec = resolver.event_filters[0]
        self.assertIsNone(spec.column)
        self.assertEqual(spec.json_path, "$.ip")

    def test_event_time_maps_to_string_time_column(self):
        """event_time 是字符串时间列（与 dtEventTime 同源），映射 dtEventTime，且不要求数值"""
        resolver = self._resolver(
            [
                {
                    "field": "event_time",
                    "display_name": "事件时间",
                    "operator": EventFilterOperator.EQUAL.value,
                    "value": "2026-08-06 10:00:00",
                }
            ]
        )
        spec = resolver.event_filters[0]
        self.assertEqual(spec.column, "dtEventTime")
        self.assertFalse(spec.requires_numeric)
        self.assertEqual(spec.json_path, "")

    def test_matched_event_filter_uses_column_directly(self):
        """列模式过滤 SQL 应直接引用 matched_event.operator，不含 JSON_EXTRACT_STRING"""
        resolver = self._resolver(
            [
                {
                    "field": "operator",
                    "display_name": "责任人",
                    "operator": EventFilterOperator.EQUAL.value,
                    "value": "xxx",
                }
            ]
        )
        base_expression = exp.select(
            exp.column("risk_id", table="risk"),
            exp.column("strategy_id", table="risk"),
            exp.column("raw_event_id", table="risk"),
            exp.column("event_time", table="risk"),
            exp.column("event_end_time", table="risk"),
        ).from_("risk")
        components_builder = BkBaseQueryComponentsBuilder(
            resolver=resolver,
            duplicate_field_map={},
            thedate_range=None,
            table_name="risk_event",
        )
        components = components_builder.build(base_expression)
        matched_sql = components.matched_event.sql(dialect="mysql")
        self.assertIn("matched_event_src.operator", matched_sql)
        self.assertNotIn("JSON_EXTRACT_STRING", matched_sql)

    def test_mixed_filter_combines_column_and_json(self):
        """基本字段与 event_data 字段混合时，SQL 同时含列条件与 JSON_EXTRACT_STRING，AND 连接"""
        resolver = self._resolver(
            [
                {
                    "field": "operator",
                    "display_name": "责任人",
                    "operator": EventFilterOperator.EQUAL.value,
                    "value": "xxx",
                },
                {
                    "field": "event_data.ip",
                    "display_name": "IP",
                    "operator": EventFilterOperator.EQUAL.value,
                    "value": "1.1.1.1",
                },
            ]
        )
        base_expression = exp.select(
            exp.column("risk_id", table="risk"),
            exp.column("strategy_id", table="risk"),
            exp.column("raw_event_id", table="risk"),
            exp.column("event_time", table="risk"),
            exp.column("event_end_time", table="risk"),
        ).from_("risk")
        components_builder = BkBaseQueryComponentsBuilder(
            resolver=resolver,
            duplicate_field_map={},
            thedate_range=None,
            table_name="risk_event",
        )
        components = components_builder.build(base_expression)
        matched_sql = components.matched_event.sql(dialect="mysql")
        self.assertIn("matched_event_src.operator", matched_sql)
        self.assertIn("JSON_EXTRACT_STRING", matched_sql)

    def test_event_time_string_range_two_conditions(self):
        """event_time 字符串时间列区间：>= 与 < 直接字符串比较，无 CAST"""
        resolver = self._resolver(
            [
                {
                    "field": "event_time",
                    "display_name": "事件时间",
                    "operator": EventFilterOperator.GREATER_THAN_EQUAL.value,
                    "value": "2026-08-06 10:00:00",
                },
                {
                    "field": "event_time",
                    "display_name": "事件时间",
                    "operator": EventFilterOperator.LESS_THAN.value,
                    "value": "2026-08-06 10:00:01",
                },
            ]
        )
        base_expression = exp.select(
            exp.column("risk_id", table="risk"),
            exp.column("strategy_id", table="risk"),
            exp.column("raw_event_id", table="risk"),
            exp.column("event_time", table="risk"),
            exp.column("event_end_time", table="risk"),
        ).from_("risk")
        components_builder = BkBaseQueryComponentsBuilder(
            resolver=resolver,
            duplicate_field_map={},
            thedate_range=None,
            table_name="risk_event",
        )
        components = components_builder.build(base_expression)
        matched_sql = components.matched_event.sql(dialect="mysql")
        self.assertIn("matched_event_src.dtEventTime >= '2026-08-06 10:00:00'", matched_sql)
        self.assertIn("matched_event_src.dtEventTime < '2026-08-06 10:00:01'", matched_sql)
        self.assertNotIn("CAST(matched_event_src.dtEventTime", matched_sql)

    def test_event_time_numeric_value_uses_string_comparison_without_cast(self):
        """列模式：event_time 传数值时间戳仍走字符串比较、禁止 CAST（CAST 字符串时间列为 0/NULL 会静默错）"""
        resolver = self._resolver(
            [
                {
                    "field": "event_time",
                    "display_name": "事件时间",
                    "operator": EventFilterOperator.GREATER_THAN.value,
                    "value": 1700000000,
                }
            ]
        )
        spec = resolver.event_filters[0]
        # 字段级判定：event_time 非数值列，即使值是数值也不标记 requires_numeric
        self.assertFalse(spec.requires_numeric)
        base_expression = exp.select(
            exp.column("risk_id", table="risk"),
            exp.column("strategy_id", table="risk"),
            exp.column("raw_event_id", table="risk"),
            exp.column("event_time", table="risk"),
            exp.column("event_end_time", table="risk"),
        ).from_("risk")
        components_builder = BkBaseQueryComponentsBuilder(
            resolver=resolver,
            duplicate_field_map={},
            thedate_range=None,
            table_name="risk_event",
        )
        components = components_builder.build(base_expression)
        matched_sql = components.matched_event.sql(dialect="mysql")
        self.assertIn("matched_event_src.dtEventTime > 1700000000", matched_sql)
        self.assertNotIn("CAST(matched_event_src.dtEventTime", matched_sql)

    def test_strategy_id_numeric_operator_casts_to_double(self):
        """列模式：strategy_id 数值比较保留 CAST（词序比较 "9" > "100" 为真，数值比较必须 CAST）"""
        resolver = self._resolver(
            [
                {
                    "field": "strategy_id",
                    "display_name": "策略ID",
                    "operator": EventFilterOperator.GREATER_THAN.value,
                    "value": "100",
                }
            ]
        )
        spec = resolver.event_filters[0]
        # 字段级判定：strategy_id 为数值列，字符串形态的数字也标记 requires_numeric
        self.assertTrue(spec.requires_numeric)
        base_expression = exp.select(
            exp.column("risk_id", table="risk"),
            exp.column("strategy_id", table="risk"),
            exp.column("raw_event_id", table="risk"),
            exp.column("event_time", table="risk"),
            exp.column("event_end_time", table="risk"),
        ).from_("risk")
        components_builder = BkBaseQueryComponentsBuilder(
            resolver=resolver,
            duplicate_field_map={},
            thedate_range=None,
            table_name="risk_event",
        )
        components = components_builder.build(base_expression)
        matched_sql = components.matched_event.sql(dialect="mysql")
        self.assertIn("CAST(matched_event_src.strategy_id AS DOUBLE) > 100", matched_sql)


class TestListRiskBkSecPushStatus(SimpleTestCase):
    """风险列表：BKSEC 发单状态字段的响应输出与筛选"""

    def setUp(self):
        super().setUp()
        # 列表序列化会读取 BKSEC feature；这在 SimpleTestCase 下会触发数据库查询，统一 mock 掉。
        feature_patcher = mock.patch(
            "apps.feature.handlers.FeatureHandler",
            return_value=mock.Mock(check=mock.Mock(return_value=False)),
        )
        feature_patcher.start()
        self.addCleanup(feature_patcher.stop)

    @staticmethod
    def _scope_data(data: dict) -> dict:
        return {"scope_type": ScopeType.CROSS_SCENE, **data}

    def test_filter_single_value_is_split_into_list(self):
        """单个取值按通用逻辑转为列表，供 __in 之外的 OR 匹配使用"""
        serializer = ListRiskRequestSerializer(data=self._scope_data({"bksec_push_status": "success"}))
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(serializer.validated_data["bksec_push_status"], ["success"])

    def test_filter_multi_value_is_supported(self):
        """多个取值逗号拼接"""
        serializer = ListRiskRequestSerializer(data=self._scope_data({"bksec_push_status": "success,failed"}))
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(serializer.validated_data["bksec_push_status"], ["success", "failed"])

    def test_filter_invalid_value_is_rejected(self):
        """非法取值直接报错，避免静默返回空列表"""
        serializer = ListRiskRequestSerializer(data=self._scope_data({"bksec_push_status": "sent"}))
        self.assertFalse(serializer.is_valid())
        self.assertIn("bksec_push_status", serializer.errors)

    def test_filter_not_provided_is_valid(self):
        """不传时不进入 validated_data"""
        serializer = ListRiskRequestSerializer(data=self._scope_data({}))
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertNotIn("bksec_push_status", serializer.validated_data)

    def test_response_contains_push_status(self):
        """列表响应输出 bksec_push_status，默认值为 not_pushed"""
        strategy = Strategy(strategy_id=1, namespace="test", strategy_name="测试策略")
        strategy.prefetched_tags = []
        risk = Risk(risk_id="risk_bksec", strategy=strategy, bksec_push_status=BkSecPushStatus.FAILED)
        risk.event_content_short = ""
        self.assertEqual(ListRiskResponseSerializer(instance=risk).data["bksec_push_status"], "failed")
        default_risk = Risk(risk_id="risk_bksec_default", strategy=strategy)
        default_risk.event_content_short = ""
        self.assertEqual(ListRiskResponseSerializer(instance=default_risk).data["bksec_push_status"], "not_pushed")
