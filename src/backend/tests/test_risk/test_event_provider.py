# -*- coding: utf-8 -*-
"""
EventProvider 和 EventProviderSqlBuilder 测试

测试设计原则：
1. EventProviderSqlBuilder：完整 SQL 验证，一个测试覆盖所有聚合函数
2. EventProvider：精简但覆盖全面，验证类型匹配和参数传递
"""
from datetime import datetime
from unittest import mock

from bk_resource.exceptions import APIRequestError
from django.conf import settings
from django.test import override_settings
from jinja2 import Environment, nodes

from core.sql.constants import AggregateType, FieldType
from services.web.risk.constants import EVENT_QUERY_FAILED, AggregationFunction
from services.web.risk.handlers.event_provider_sql import (
    EventAggregateSqlBuilder,
    EventFieldConfig,
)
from services.web.risk.report.providers import EventProvider
from tests.base import TestCase


class TestEventProviderSqlBuilder(TestCase):
    """EventProviderSqlBuilder SQL 完整性测试"""

    TABLE_NAME = "591_test_table.doris"
    STRATEGY_ID = 1001
    RAW_EVENT_ID = "raw_event_abc"
    START_TIME = 1735689600000  # 2025-01-01 00:00:00 UTC (TestEventProviderSqlBuilder 专用)
    END_TIME = 1735776000000  # 2025-01-02 00:00:00 UTC (TestEventProviderSqlBuilder 专用)

    # 基础 WHERE 条件（复用）
    BASE_WHERE = (
        f"WHERE `t`.`strategy_id`={STRATEGY_ID} "
        f"AND `t`.`raw_event_id`='{RAW_EVENT_ID}' "
        f"AND `t`.`dtEventTimeStamp`>={START_TIME} AND `t`.`dtEventTimeStamp`<{END_TIME} "
        "AND `t`.`thedate`>='20250101' AND `t`.`thedate`<='20250102'"
    )

    def setUp(self):
        self.builder = EventAggregateSqlBuilder(
            table_name=self.TABLE_NAME,
            strategy_id=self.STRATEGY_ID,
            raw_event_id=self.RAW_EVENT_ID,
            start_time=self.START_TIME,
            end_time=self.END_TIME,
        )

    # --- LIST/LIST_DISTINCT 非 STRING 字段跳过 CAST 验证 ---

    def test_aggregate_sql_list_distinct_long_field_no_cast(self):
        """测试 LIST_DISTINCT 聚合对 LONG 类型字段不做 CAST

        GROUP_CONCAT 要求参数是 STRING 类型，即使 field_type 是 LONG，
        也应跳过 CAST，直接使用 JSON_EXTRACT_STRING 输出。
        """
        fields = [
            EventFieldConfig.event_data(
                field_name="gse索引",
                display_name="gse索引",
                field_type=FieldType.LONG,  # 字段类型是 LONG
                aggregate=AggregateType.LIST_DISTINCT,  # 但聚合是 LIST_DISTINCT
            )
        ]
        sql = self.builder.build_aggregate_sql(fields)

        expected = (
            "SELECT GROUP_CONCAT(DISTINCT JSON_EXTRACT_STRING(`t`.`event_data`,'$.gse索引')) `gse索引` "
            f"FROM {self.TABLE_NAME} `t` {self.BASE_WHERE}"
        )
        self.assertEqual(sql, expected)

    def test_aggregate_sql_list_long_field_no_cast(self):
        """测试 LIST 聚合对 LONG 类型字段不做 CAST"""
        fields = [
            EventFieldConfig.event_data(
                field_name="event_count",
                display_name="event_count",
                field_type=FieldType.LONG,
                aggregate=AggregateType.LIST,
            )
        ]
        sql = self.builder.build_aggregate_sql(fields)

        expected = (
            "SELECT GROUP_CONCAT(JSON_EXTRACT_STRING(`t`.`event_data`,'$.event_count')) `event_count` "
            f"FROM {self.TABLE_NAME} `t` {self.BASE_WHERE}"
        )
        self.assertEqual(sql, expected)

    # --- 聚合查询 SQL 完整验证 ---

    def test_aggregate_sql_count(self):
        """测试 COUNT 聚合 SQL"""
        fields = [
            EventFieldConfig.event_data(
                field_name="event_id",
                display_name="event_id",
                field_type=FieldType.LONG,
                aggregate=AggregateType.COUNT,
            )
        ]
        sql = self.builder.build_aggregate_sql(fields)

        expected = (
            "SELECT COUNT(CAST(JSON_EXTRACT_STRING(`t`.`event_data`,'$.event_id') AS BIGINT)) `event_id` "
            f"FROM {self.TABLE_NAME} `t` {self.BASE_WHERE}"
        )
        self.assertEqual(sql, expected)

    def test_aggregate_sql_count_distinct(self):
        """测试 COUNT_DISTINCT 聚合 SQL"""
        fields = [
            EventFieldConfig.event_data(
                field_name="user_id",
                display_name="user_id",
                field_type=FieldType.STRING,
                aggregate=AggregateType.DISCOUNT,
            )
        ]
        sql = self.builder.build_aggregate_sql(fields)

        # DISCOUNT 当前映射为 COUNT（非 COUNT DISTINCT）
        expected = (
            "SELECT COUNT(DISTINCT JSON_EXTRACT_STRING(`t`.`event_data`,'$.user_id')) `user_id` "
            f"FROM {self.TABLE_NAME} `t` {self.BASE_WHERE}"
        )
        self.assertEqual(sql, expected)

    def test_aggregate_sql_sum(self):
        """测试 SUM 聚合 SQL（LONG 类型 CAST 到 BIGINT）"""
        fields = [
            EventFieldConfig.event_data(
                field_name="amount",
                display_name="amount",
                field_type=FieldType.LONG,
                aggregate=AggregateType.SUM,
            )
        ]
        sql = self.builder.build_aggregate_sql(fields)

        expected = (
            "SELECT SUM(CAST(JSON_EXTRACT_STRING(`t`.`event_data`,'$.amount') AS BIGINT)) `amount` "
            f"FROM {self.TABLE_NAME} `t` {self.BASE_WHERE}"
        )
        self.assertEqual(sql, expected)

    def test_aggregate_sql_avg(self):
        """测试 AVG 聚合 SQL"""
        fields = [
            EventFieldConfig.event_data(
                field_name="score",
                display_name="score",
                field_type=FieldType.LONG,
                aggregate=AggregateType.AVG,
            )
        ]
        sql = self.builder.build_aggregate_sql(fields)

        expected = (
            "SELECT AVG(CAST(JSON_EXTRACT_STRING(`t`.`event_data`,'$.score') AS BIGINT)) `score` "
            f"FROM {self.TABLE_NAME} `t` {self.BASE_WHERE}"
        )
        self.assertEqual(sql, expected)

    def test_aggregate_sql_max(self):
        """测试 MAX 聚合 SQL"""
        fields = [
            EventFieldConfig.event_data(
                field_name="price",
                display_name="price",
                field_type=FieldType.LONG,
                aggregate=AggregateType.MAX,
            )
        ]
        sql = self.builder.build_aggregate_sql(fields)

        expected = (
            "SELECT MAX(CAST(JSON_EXTRACT_STRING(`t`.`event_data`,'$.price') AS BIGINT)) `price` "
            f"FROM {self.TABLE_NAME} `t` {self.BASE_WHERE}"
        )
        self.assertEqual(sql, expected)

    def test_aggregate_sql_min(self):
        """测试 MIN 聚合 SQL"""
        fields = [
            EventFieldConfig.event_data(
                field_name="latency",
                display_name="latency",
                field_type=FieldType.LONG,
                aggregate=AggregateType.MIN,
            )
        ]
        sql = self.builder.build_aggregate_sql(fields)

        expected = (
            "SELECT MIN(CAST(JSON_EXTRACT_STRING(`t`.`event_data`,'$.latency') AS BIGINT)) `latency` "
            f"FROM {self.TABLE_NAME} `t` {self.BASE_WHERE}"
        )
        self.assertEqual(sql, expected)

    def test_aggregate_sql_list(self):
        """测试 LIST 聚合 SQL（GROUP_CONCAT）"""
        fields = [
            EventFieldConfig.event_data(
                field_name="action",
                display_name="action",
                field_type=FieldType.STRING,
                aggregate=AggregateType.LIST,
            )
        ]
        sql = self.builder.build_aggregate_sql(fields)

        expected = (
            "SELECT GROUP_CONCAT(JSON_EXTRACT_STRING(`t`.`event_data`,'$.action')) `action` "
            f"FROM {self.TABLE_NAME} `t` {self.BASE_WHERE}"
        )
        self.assertEqual(sql, expected)

    def test_aggregate_sql_list_distinct(self):
        """测试 LIST_DISTINCT 聚合 SQL"""
        fields = [
            EventFieldConfig.event_data(
                field_name="category",
                display_name="category",
                field_type=FieldType.STRING,
                aggregate=AggregateType.LIST_DISTINCT,
            )
        ]
        sql = self.builder.build_aggregate_sql(fields)

        expected = (
            "SELECT GROUP_CONCAT(DISTINCT JSON_EXTRACT_STRING(`t`.`event_data`,'$.category')) `category` "
            f"FROM {self.TABLE_NAME} `t` {self.BASE_WHERE}"
        )
        self.assertEqual(sql, expected)

    # --- First / Latest SQL 完整验证 ---

    def test_first_sql(self):
        """测试 FIRST SQL（ORDER BY ASC LIMIT 1）"""
        fields = [
            EventFieldConfig.event_data(
                field_name="username",
                display_name="username",
                field_type=FieldType.STRING,
            )
        ]
        sql = self.builder.build_first_sql(fields)

        expected = (
            "SELECT JSON_EXTRACT_STRING(`t`.`event_data`,'$.username') `username` "
            f"FROM {self.TABLE_NAME} `t` {self.BASE_WHERE} "
            "ORDER BY `t`.`dtEventTimeStamp` ASC,`t`.`event_id` ASC LIMIT 1"
        )
        self.assertEqual(sql, expected)

    def test_latest_sql(self):
        """测试 LATEST SQL（ORDER BY DESC LIMIT 1）"""
        fields = [
            EventFieldConfig.event_data(
                field_name="ip",
                display_name="ip",
                field_type=FieldType.STRING,
            )
        ]
        sql = self.builder.build_latest_sql(fields)

        expected = (
            "SELECT JSON_EXTRACT_STRING(`t`.`event_data`,'$.ip') `ip` "
            f"FROM {self.TABLE_NAME} `t` {self.BASE_WHERE} "
            "ORDER BY `t`.`dtEventTimeStamp` DESC,`t`.`event_id` DESC LIMIT 1"
        )
        self.assertEqual(sql, expected)

    # --- 类型转换验证 ---

    def test_field_type_cast_double(self):
        """测试 DOUBLE 类型的 CAST"""
        fields = [
            EventFieldConfig.event_data(
                field_name="rate",
                display_name="rate",
                field_type=FieldType.DOUBLE,
                aggregate=AggregateType.SUM,
            )
        ]
        sql = self.builder.build_aggregate_sql(fields)

        expected = (
            "SELECT SUM(CAST(JSON_EXTRACT_STRING(`t`.`event_data`,'$.rate') AS DOUBLE)) `rate` "
            f"FROM {self.TABLE_NAME} `t` {self.BASE_WHERE}"
        )
        self.assertEqual(sql, expected)

    def test_field_type_string_no_cast(self):
        """测试 STRING 类型无需 CAST（first/latest 场景）"""
        fields = [
            EventFieldConfig.event_data(
                field_name="name",
                display_name="name",
                field_type=FieldType.STRING,
            )
        ]
        sql = self.builder.build_first_sql(fields)

        expected = (
            "SELECT JSON_EXTRACT_STRING(`t`.`event_data`,'$.name') `name` "
            f"FROM {self.TABLE_NAME} `t` {self.BASE_WHERE} "
            "ORDER BY `t`.`dtEventTimeStamp` ASC,`t`.`event_id` ASC LIMIT 1"
        )
        self.assertEqual(sql, expected)

    # --- 普通表字段（非 JSON 下钻）---

    def test_aggregate_sql_table_column(self):
        """测试普通表字段聚合（非 JSON 下钻）"""
        fields = [
            EventFieldConfig(
                raw_name="dtEventTimeStamp",
                display_name="min_time",
                field_type=FieldType.LONG,
                aggregate=AggregateType.MIN,
            )
        ]
        sql = self.builder.build_aggregate_sql(fields)

        expected = "SELECT MIN(`t`.`dtEventTimeStamp`) `min_time` " f"FROM {self.TABLE_NAME} `t` {self.BASE_WHERE}"
        self.assertEqual(sql, expected)

    def test_count_star(self):
        """测试 build_count_sql 生成正确的 COUNT(*) SQL"""
        sql = self.builder.build_count_sql()

        expected = f"SELECT COUNT(*) `count` FROM {self.TABLE_NAME} `t` {self.BASE_WHERE} LIMIT 1"
        self.assertEqual(sql, expected)

    # --- 边界情况 ---

    def test_empty_fields_returns_none(self):
        """测试空字段列表返回 None"""
        self.assertIsNone(self.builder.build_aggregate_sql([]))
        self.assertIsNone(self.builder.build_first_sql([]))
        self.assertIsNone(self.builder.build_latest_sql([]))


class TestEventProviderMatch(TestCase):
    """EventProvider.match() 匹配测试"""

    def setUp(self):
        self.provider = EventProvider(risk_id="test_risk_123")

    def _parse_expr(self, expr: str) -> nodes.Node:
        """解析 Jinja2 表达式为 AST 节点"""
        env = Environment()
        template = env.parse(f"{{{{ {expr} }}}}")
        return template.body[0].nodes[0]

    def test_match_all_aggregation_functions(self):
        """测试所有聚合函数的匹配"""
        for func in AggregationFunction.values:
            with self.subTest(function=func):
                node = self._parse_expr(f"{func}(event.field)")
                result = self.provider.match(node)
                self.assertTrue(result.matched, f"函数 {func} 应该被匹配")
                self.assertEqual(result.call_args["function"], func)
                self.assertEqual(result.call_args["field_name"], "field")
                # 验证用于渲染器 hash 计算的字段
                self.assertEqual(result.call_args["args"], ["event.field"])
                self.assertEqual(result.call_args["kwargs"], {})
                self.assertEqual(result.original_expr, f"{func}(event.field)")

    def test_match_returns_provider_instance(self):
        """测试匹配结果包含正确的 Provider 实例"""
        node = self._parse_expr("count(event.event_id)")
        result = self.provider.match(node)
        self.assertIs(result.provider, self.provider)

    def test_no_match_non_event_field(self):
        """测试不匹配非 event 字段"""
        node = self._parse_expr("count(risk.field)")
        self.assertFalse(self.provider.match(node).matched)

    def test_no_match_unknown_function(self):
        """测试不匹配未知函数"""
        node = self._parse_expr("unknown_func(event.field)")
        self.assertFalse(self.provider.match(node).matched)

    def test_no_match_simple_variable(self):
        """测试不匹配简单变量访问"""
        node = self._parse_expr("event.field")
        self.assertFalse(self.provider.match(node).matched)

    def test_no_match_no_args(self):
        """测试不匹配无参函数"""
        node = self._parse_expr("count()")
        self.assertFalse(self.provider.match(node).matched)


@override_settings(REPORT_PROVIDER_MAX_RETRIES=2, REPORT_PROVIDER_RETRY_DELAY=0)
@mock.patch("apps.meta.models.GlobalMetaConfig.get")
@mock.patch("services.web.risk.report.providers.api.bk_base.query_sync")
class TestEventProviderGet(TestCase):
    """EventProvider.get() 集成测试

    Mock BKBase API，验证参数传递和结果解析。
    """

    def setUp(self):
        self.mock_risk = mock.MagicMock()
        self.mock_risk.risk_id = "test_risk_123"
        self.mock_risk.strategy_id = 1001
        self.mock_risk.raw_event_id = "raw_event_abc"
        self.mock_risk.event_time = datetime(2026, 1, 1, 0, 0, 0)
        self.mock_risk.event_end_time = datetime(2026, 1, 2, 0, 0, 0)
        self.mock_risk.strategy = None

        # 使用 risk_id 初始化，然后设置 _risk 跳过数据库查询
        self.provider = EventProvider(risk_id=self.mock_risk.risk_id)
        self.provider._risk = self.mock_risk

    def test_get_all_aggregate_functions(self, mock_query_sync, mock_global_config):
        """测试所有聚合函数的 get 调用"""
        mock_global_config.return_value = "591_test_table"

        test_cases = [
            # (function, field_name, mock_result, expected_value)
            ("count", "event_id", {"event_id": 100}, 100),
            ("count_distinct", "user_id", {"user_id": 50}, 50),
            ("sum", "amount", {"amount": 999}, 999),
            ("avg", "score", {"score": 85.5}, 85.5),
            ("max", "price", {"price": 1000}, 1000),
            ("min", "latency", {"latency": 10}, 10),
            ("first", "username", {"username": "alice"}, "alice"),
            ("latest", "ip", {"ip": "192.168.1.1"}, "192.168.1.1"),
            ("list", "action", {"action": "read,write,delete"}, "read,write,delete"),
            ("list_distinct", "category", {"category": "a,b,c"}, "a,b,c"),
        ]

        for function, field_name, mock_result, expected in test_cases:
            with self.subTest(function=function):
                mock_query_sync.return_value = {"list": [mock_result]}
                result = self.provider.get(function=function, field_name=field_name)
                self.assertEqual(result, expected)
                mock_query_sync.assert_called()

    def test_get_passes_correct_sql_to_api(self, mock_query_sync, mock_global_config):
        """测试 SQL 正确传递给 API"""
        mock_global_config.return_value = "591_test_table"
        mock_query_sync.return_value = {"list": [{"event_id": 100}]}

        with mock.patch("services.web.risk.report.providers.bkbase_query.query_sync", wraps=mock_query_sync) as query:
            self.provider.get(function="count", field_name="event_id")
        self.assertEqual(query.call_args.kwargs["scene"], "risk_report_event_aggregate")
        self.assertEqual(mock_global_config.call_args.kwargs["instance_key"], settings.DEFAULT_NAMESPACE)

        # 验证 query_sync 被调用，且 sql 参数包含关键元素
        call_kwargs = mock_query_sync.call_args.kwargs
        sql = call_kwargs.get("sql", "")
        self.assertIn("COUNT", sql)
        self.assertIn("event_id", sql)
        self.assertIn("591_test_table.doris", sql)
        self.assertIn(str(self.mock_risk.strategy_id), sql)

    def test_get_empty_result_returns_none(self, mock_query_sync, mock_global_config):
        """测试空结果返回 None"""
        mock_global_config.return_value = "591_test_table"
        mock_query_sync.return_value = {"list": []}

        result = self.provider.get(function="count", field_name="event_id")
        self.assertIsNone(result)

    def test_get_without_required_params_returns_none(self, mock_query_sync, mock_global_config):
        """测试缺少必需参数返回 None"""
        self.assertIsNone(self.provider.get(field_name="event_id"))
        self.assertIsNone(self.provider.get(function="count"))
        mock_query_sync.assert_not_called()

    def test_get_unsupported_function_returns_none(self, mock_query_sync, mock_global_config):
        """测试不支持的函数返回 None"""
        result = self.provider.get(function="unsupported", field_name="event_id")
        self.assertIsNone(result)
        mock_query_sync.assert_not_called()

    def test_get_retries_api_error_then_success(self, mock_query_sync, mock_global_config):
        """测试 API 临时异常会在事件接口层重试"""
        mock_global_config.return_value = "591_test_table"
        mock_query_sync.side_effect = [APIRequestError(), {"list": [{"event_id": 1}]}]

        result = self.provider.get(function="count", field_name="event_id")

        self.assertEqual(result, 1)
        self.assertEqual(mock_query_sync.call_count, 2)

    def test_get_api_error_returns_placeholder(self, mock_query_sync, mock_global_config):
        """测试 API 异常重试耗尽后返回占位符"""
        mock_global_config.return_value = "591_test_table"
        mock_query_sync.side_effect = APIRequestError()

        result = self.provider.get(function="count", field_name="event_id")
        self.assertEqual(result, EVENT_QUERY_FAILED)
        self.assertEqual(mock_query_sync.call_count, settings.REPORT_PROVIDER_MAX_RETRIES + 1)

    def test_get_sql_build_error_is_not_retried(self, mock_query_sync, mock_global_config):
        """测试本地 SQL 构建错误不触发接口重试"""
        mock_global_config.return_value = "591_test_table"

        with mock.patch.object(self.provider, "_build_sql", side_effect=ValueError("bad sql")):
            result = self.provider.get(function="count", field_name="event_id")

        self.assertEqual(result, EVENT_QUERY_FAILED)
        mock_query_sync.assert_not_called()

    def test_get_unexpected_error_returns_placeholder(self, mock_query_sync, mock_global_config):
        """测试未预期异常返回占位符"""
        mock_global_config.return_value = "591_test_table"
        mock_query_sync.side_effect = Exception("Unexpected error")

        result = self.provider.get(function="count", field_name="event_id")
        self.assertEqual(result, EVENT_QUERY_FAILED)


class TestEventProviderFieldType(TestCase):
    """EventProvider 字段类型推断测试"""

    def setUp(self):
        self.mock_risk = mock.MagicMock()
        self.mock_risk.risk_id = "test_risk_123"
        self.mock_risk.strategy_id = 1001
        self.mock_risk.raw_event_id = "raw_event_abc"
        self.mock_risk.event_time = datetime(2026, 1, 1, 0, 0, 0)
        self.mock_risk.event_end_time = datetime(2026, 1, 2, 0, 0, 0)

        # 使用 risk_id 初始化，然后设置 _risk 跳过数据库查询
        self.provider = EventProvider(risk_id=self.mock_risk.risk_id)
        self.provider._risk = self.mock_risk

    def test_get_field_type_from_strategy(self):
        """测试从策略配置获取字段类型"""
        self.mock_risk.strategy = mock.MagicMock()
        self.mock_risk.strategy.configs = {
            "select": [
                {"display_name": "amount", "field_type": "long"},
                {"display_name": "rate", "field_type": "double"},
                {"display_name": "name", "field_type": "string"},
            ]
        }

        # 从策略获取
        self.assertEqual(self.provider._get_field_type("amount", "sum"), FieldType.LONG)
        self.assertEqual(self.provider._get_field_type("rate", "avg"), FieldType.DOUBLE)
        self.assertEqual(self.provider._get_field_type("name", "first"), FieldType.STRING)

    def test_get_field_type_fallback_by_aggregate(self):
        """测试根据聚合类型 fallback"""
        self.mock_risk.strategy = None

        # sum/avg 默认 LONG
        self.assertEqual(self.provider._get_field_type("unknown", "sum"), FieldType.LONG)
        self.assertEqual(self.provider._get_field_type("unknown", "avg"), FieldType.LONG)
        # 其他默认 STRING
        self.assertEqual(self.provider._get_field_type("unknown", "first"), FieldType.STRING)
        self.assertEqual(self.provider._get_field_type("unknown", "count"), FieldType.STRING)


class TestRiskEventAggregateSqlBuilderStorageSuffix(TestCase):
    """RiskEventAggregateSqlBuilder.get_rt_id() 存储后缀测试

    注：_apply_storage_suffix 逻辑已移至 RiskEventAggregateSqlBuilder.get_rt_id()
    """

    @mock.patch("apps.meta.models.GlobalMetaConfig.get")
    def test_get_rt_id_applies_suffix(self, mock_global_config):
        """测试 get_rt_id 追加 doris 后缀"""
        from services.web.risk.handlers.event_provider_sql import (
            RiskEventAggregateSqlBuilder,
        )

        mock_global_config.return_value = "591_test_table"
        result = RiskEventAggregateSqlBuilder.get_rt_id()
        self.assertEqual(result, "591_test_table.doris")

    @mock.patch("apps.meta.models.GlobalMetaConfig.get")
    def test_get_rt_id_not_duplicate_suffix(self, mock_global_config):
        """测试 get_rt_id 不重复追加后缀"""
        from services.web.risk.handlers.event_provider_sql import (
            RiskEventAggregateSqlBuilder,
        )

        mock_global_config.return_value = "591_test_table.doris"
        result = RiskEventAggregateSqlBuilder.get_rt_id()
        self.assertEqual(result, "591_test_table.doris")

    @mock.patch("apps.meta.models.GlobalMetaConfig.get")
    def test_get_rt_id_empty_returns_empty(self, mock_global_config):
        """测试空配置返回空字符串"""
        from services.web.risk.handlers.event_provider_sql import (
            RiskEventAggregateSqlBuilder,
        )

        mock_global_config.return_value = ""
        result = RiskEventAggregateSqlBuilder.get_rt_id()
        self.assertEqual(result, "")


class TestEventProviderLazyLoad(TestCase):
    """EventProvider 惰性加载测试"""

    def test_init_with_risk_id(self):
        """测试用 risk_id 初始化"""
        provider = EventProvider(risk_id="test_risk_456")

        self.assertEqual(provider.risk_id, "test_risk_456")
        # _risk 此时为 None，访问 risk property 会触发数据库查询
        self.assertIsNone(provider._risk)


class TestCeilToSecond(TestCase):
    """测试 ceil_to_second 函数"""

    def test_ceil_with_microseconds(self):
        """测试有微秒时向上取整"""
        from core.utils.time import ceil_to_second

        dt = datetime(2026, 1, 1, 12, 30, 45, 500000)  # 有 500ms
        result = ceil_to_second(dt)

        self.assertEqual(result.second, 46)
        self.assertEqual(result.microsecond, 0)

    def test_no_ceil_without_microseconds(self):
        """测试无微秒时不变"""
        from core.utils.time import ceil_to_second

        dt = datetime(2026, 1, 1, 12, 30, 45, 0)
        result = ceil_to_second(dt)

        self.assertEqual(result.second, 45)
        self.assertEqual(result.microsecond, 0)

    def test_none_input_returns_none(self):
        """测试 None 输入返回 None"""
        from core.utils.time import ceil_to_second

        self.assertIsNone(ceil_to_second(None))


class TestRiskEventAggregateSqlBuilder(TestCase):
    """测试 RiskEventAggregateSqlBuilder（从 Risk 对象初始化）"""

    def setUp(self):
        from datetime import timedelta
        from unittest import mock

        from django.utils import timezone

        from services.web.risk.models import Risk
        from services.web.strategy_v2.models import Strategy

        self.Risk = Risk
        self.Strategy = Strategy

        self.mock_config = mock.patch(
            "apps.meta.models.GlobalMetaConfig.get",
            return_value="591_test_event_table",
        )
        self.config_get = self.mock_config.start()

        self.strategy = Strategy.objects.create(
            strategy_id=9999,
            strategy_name="Test Strategy",
            namespace="report_namespace",
        )

        now = timezone.now()
        self.risk = Risk.objects.create(
            risk_id="test_risk_001",
            strategy_id=self.strategy.strategy_id,
            raw_event_id="raw_event_001",
            event_time=now - timedelta(hours=1),
            event_end_time=now,
        )

    def tearDown(self):
        self.mock_config.stop()
        self.Risk.objects.filter(risk_id="test_risk_001").delete()
        self.Strategy.objects.filter(strategy_id=9999).delete()

    def test_init_from_risk(self):
        """测试从 Risk 对象初始化"""
        from services.web.risk.handlers.event_provider_sql import (
            RiskEventAggregateSqlBuilder,
        )

        builder = RiskEventAggregateSqlBuilder(self.risk)

        self.assertEqual(builder.strategy_id, self.risk.strategy_id)
        self.assertEqual(builder.raw_event_id, self.risk.raw_event_id)
        self.assertIsNotNone(builder.start_time)
        self.assertIsNotNone(builder.end_time)

    def test_get_rt_id(self):
        """测试获取结果表 ID"""
        from services.web.risk.handlers.event_provider_sql import (
            RiskEventAggregateSqlBuilder,
        )

        rt_id = RiskEventAggregateSqlBuilder.get_rt_id()

        self.assertIn("591_test_event_table", rt_id)
        self.assertTrue(rt_id.endswith(".doris"))

    def test_build_count_sql(self):
        """测试构建 COUNT(*) SQL — 使用 build_count_sql"""
        from services.web.risk.handlers.event_provider_sql import (
            RiskEventAggregateSqlBuilder,
        )

        self.risk.event_time = datetime.fromisoformat("2025-01-01T23:59:59+08:00")
        self.risk.event_end_time = self.risk.event_time
        builder = RiskEventAggregateSqlBuilder(self.risk)
        sql = builder.build_count_sql()
        self.assertEqual(self.config_get.call_args.kwargs["instance_key"], self.strategy.namespace)

        expected = (
            f"SELECT COUNT(*) `count` FROM {builder.table_name} `t` "
            f"WHERE `t`.`strategy_id`={builder.strategy_id} "
            f"AND `t`.`raw_event_id`='{builder.raw_event_id}' "
            "AND `t`.`dtEventTimeStamp`>=1735747199000 AND `t`.`dtEventTimeStamp`<1735747199001 "
            "AND `t`.`thedate`>='20250101' AND `t`.`thedate`<='20250101' AND `strategy_rule_id` IS NULL LIMIT 1"
        )
        self.assertEqual(sql, expected)
