# -*- coding: utf-8 -*-
"""日志工具公共协议与受控投影测试。"""

import ast
import json
import os
import subprocess
import sys
from importlib import import_module
from pathlib import Path

from django.conf import settings
from django.db.models import TextChoices
from django.test import SimpleTestCase, override_settings
from pydantic import ValidationError as PydanticValidationError

from core.exceptions import ValidationError
from services.web.query.ai_assistant import exceptions as log_exceptions
from services.web.query.ai_assistant.exceptions import (
    InvalidLogCondition,
    LogQueryFailed,
    LogQueryResponseTooLarge,
    LogQueryTimeout,
    SensitiveFieldPermissionDenied,
    UnsupportedAggregation,
    UnsupportedLogField,
)
from services.web.query.ai_assistant.log_tools import schemas as log_tool_schemas
from services.web.query.ai_assistant.log_tools.errors import map_log_query_error
from services.web.query.ai_assistant.log_tools.schemas import (
    AggregateLogsRequest,
    GetLogFieldMetadataRequest,
    JSONValueType,
    LogFieldRef,
    LogFieldType,
    SearchLogsRequest,
)
from services.web.query.ai_assistant.log_tools.sql import ProjectedLogSQLBuilder
from services.web.query.ai_assistant.schemas import SearchCondition
from services.web.query.serializers import QuerySearchConditionSerializer
from tests.test_query.test_ai_assistant.base import AIAssistantTestCase

BACKEND_ROOT = Path(__file__).resolve().parents[3]
LOG_TOOL_EXCEPTIONS = Path("services/web/query/ai_assistant/exceptions.py")
PRODUCTION_SOURCE_DIRECTORIES = ("api", "apps", "blueking", "core", "services")


class TestLogToolEnumChoices(SimpleTestCase):
    """共享协议枚举保留旧导入路径，同时给每个 value 提供可读说明。"""

    ENUM_NAMES = (
        "LogFieldType",
        "LogFieldCategory",
        "LogFieldMetadataTypeSource",
        "JSONValueType",
        "LogSortDirection",
        "StatisticsKind",
        "StatisticsUnsupportedReason",
        "AggregationMetricType",
        "AggregationDimensionType",
        "AggregationValueType",
        "AggregationTimeInterval",
        "AggregationEffectiveTimeInterval",
        "AggregationOrderDirection",
        "AggregationColumnRole",
        "AggregationResultDataType",
        "AggregationGroupKind",
    )

    def test_protocol_enums_are_labeled_choices_in_constants(self):
        """协议枚举提供中文说明且旧 Schema 导入路径仍引用同一类型。"""

        for enum_name in self.ENUM_NAMES:
            with self.subTest(enum=enum_name):
                enum_type = getattr(log_tool_schemas, enum_name)
                self.assertTrue(issubclass(enum_type, TextChoices))
                self.assertEqual(len(enum_type.choices), len(list(enum_type)))
                for member in enum_type:
                    self.assertRegex(str(member.label), r"[\u4e00-\u9fff]")

        constants = import_module("services.web.query.ai_assistant.log_tools.constants")
        for enum_name in self.ENUM_NAMES:
            with self.subTest(shared_constant=enum_name):
                self.assertIs(getattr(constants, enum_name), getattr(log_tool_schemas, enum_name))


class TestLogToolSettings(SimpleTestCase):
    """校验各类部署配置约定的启动行为。"""

    def test_auto_readability_threshold_default_and_environment_override(self):
        """默认12，环境值可覆盖；MCP公开协议不新增策略参数。"""
        for value, expected in ((None, 12), ("48", 48)):
            environment = os.environ.copy()
            environment.pop("BKAPP_AI_LOG_STATISTICS_AUTO_MIN_BUCKETS", None)
            if value is not None:
                environment["BKAPP_AI_LOG_STATISTICS_AUTO_MIN_BUCKETS"] = value
            completed = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    "import services.web.settings as config; "
                    f"assert config.AI_LOG_STATISTICS_AUTO_MIN_BUCKETS == {expected}",
                ],
                cwd=BACKEND_ROOT,
                env=environment,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)

    def test_auto_readability_threshold_must_be_positive(self):
        """无效阈值应在启动时指出配置错误，不在查询时变成业务失败。"""
        for value in ("0", "-1"):
            environment = os.environ.copy()
            environment["BKAPP_AI_LOG_STATISTICS_AUTO_MIN_BUCKETS"] = value
            completed = subprocess.run(
                [sys.executable, "-c", "import services.web.settings"],
                cwd=BACKEND_ROOT,
                env=environment,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(completed.returncode, 0)
            self.assertIn("AI_LOG_STATISTICS_AUTO_MIN_BUCKETS 必须为正整数", completed.stderr)

    def test_page_size_limit_below_public_default_fails_at_startup(self):
        environment = os.environ.copy()
        environment["BKAPP_AI_LOG_SEARCH_MAX_PAGE_SIZE"] = "19"

        completed = subprocess.run(
            [sys.executable, "-c", "import services.web.settings"],
            cwd=BACKEND_ROOT,
            env=environment,
            capture_output=True,
            text=True,
            check=False,
        )

        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("AI_LOG_SEARCH_MAX_PAGE_SIZE 不能小于公开默认值 20", completed.stderr)

    def test_aggregation_top_n_limit_has_no_startup_lower_bound(self):
        """TopN 上限按配置读取，合法请求由请求层预算校验决定。"""
        for limit in (1, 10, 50, 99):
            with self.subTest(limit=limit):
                environment = os.environ.copy()
                environment["BKAPP_AI_LOG_AGGREGATION_MAX_TOP_N"] = str(limit)
                completed = subprocess.run(
                    [
                        sys.executable,
                        "-c",
                        "import services.web.settings as config; "
                        f"assert config.AI_LOG_AGGREGATION_MAX_TOP_N == {limit}",
                    ],
                    cwd=BACKEND_ROOT,
                    env=environment,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(completed.returncode, 0, completed.stderr)


def _module_code_owners(module_code: str):
    """扫描生产源码中的 MODULE_CODE 声明，避免测试和本地生成文件污染唯一性契约。"""
    owners = []
    for source_directory in PRODUCTION_SOURCE_DIRECTORIES:
        for source_path in (BACKEND_ROOT / source_directory).rglob("*.py"):
            tree = ast.parse(source_path.read_text(encoding="utf-8-sig"), filename=str(source_path))
            relative_path = source_path.relative_to(BACKEND_ROOT)
            for node in tree.body:
                if isinstance(node, ast.ClassDef):
                    for statement in node.body:
                        if (
                            isinstance(statement, (ast.Assign, ast.AnnAssign))
                            and _module_code_value(statement) == module_code
                        ):
                            owners.append((relative_path, node.name))
                elif isinstance(node, (ast.Assign, ast.AnnAssign)) and _module_code_value(node) == module_code:
                    owners.append((relative_path, None))
    return owners


def _module_code_value(statement):
    targets = statement.targets if isinstance(statement, ast.Assign) else [statement.target]
    if not any(isinstance(target, ast.Name) and target.id == "MODULE_CODE" for target in targets):
        return None
    value = statement.value
    return value.value if isinstance(value, ast.Constant) and isinstance(value.value, str) else None


def _log_tool_exception_hierarchy():
    """解析 LogToolException 继承树，避免把同一模块内的合法子类误判为冲突。"""
    tree = ast.parse((BACKEND_ROOT / LOG_TOOL_EXCEPTIONS).read_text(encoding="utf-8-sig"))
    bases = {
        node.name: {base.id for base in node.bases if isinstance(base, ast.Name)}
        for node in tree.body
        if isinstance(node, ast.ClassDef)
    }

    def belongs_to_log_tool_exception(class_name):
        if class_name == "LogToolException":
            return True
        return any(
            base == "LogToolException" or belongs_to_log_tool_exception(base) for base in bases.get(class_name, set())
        )

    return {class_name for class_name in bases if belongs_to_log_tool_exception(class_name)}


class TestLogFieldRef(AIAssistantTestCase):
    """字段引用只允许现有日志检索可见字段及其 JSON 子路径。"""

    def test_standard_field_without_keys_is_allowed(self):
        field = LogFieldRef(raw_name="username", field_type="string")

        self.assertEqual(field.model_dump(), {"raw_name": "username", "keys": [], "field_type": "string"})
        self.assertEqual(field.field_type, LogFieldType.STRING)

    def test_start_time_is_the_only_extra_projection_field_needed_by_default_columns(self):
        field = LogFieldRef(raw_name="start_time")

        self.assertEqual(field.raw_name, "start_time")

    def test_internal_collector_fields_are_not_agent_projection_fields(self):
        for raw_name in (
            "__ext",
            "cloudId",
            "collector_config_id",
            "end_time",
            "gseIndex",
            "iterationIndex",
            "path",
            "serverIp",
            "snapshot_user_info",
        ):
            with self.subTest(raw_name=raw_name):
                with self.assertRaises(PydanticValidationError):
                    LogFieldRef(raw_name=raw_name)

    def test_all_visible_json_fields_support_multilevel_keys(self):
        container = LogFieldRef(raw_name="extend_data")
        nested = LogFieldRef(raw_name="instance_data", keys=["ticket", "detail", "id"])

        self.assertEqual(container.keys, [])
        self.assertEqual(nested.keys, ["ticket", "detail", "id"])

    def test_unknown_standard_field_is_rejected(self):
        with self.assertRaises(PydanticValidationError):
            LogFieldRef(raw_name="unknown_column")

    def test_standard_field_cannot_use_nested_keys(self):
        with self.assertRaises(PydanticValidationError):
            LogFieldRef(raw_name="username", keys=["bypass"])

    def test_extend_data_accepts_business_defined_unicode_and_punctuation_keys(self):
        for key in ("中文字段", "123field", "bad-key", "x`y", "a'b", "a:b", "a@b"):
            with self.subTest(key=key):
                field = LogFieldRef(raw_name="extend_data", keys=[key])
                self.assertEqual(field.keys, [key])

    def test_unsupported_json_keys_fail_before_querying(self):
        """不可查询键和控制字符在请求阶段拒绝，不伪装成字段缺失。"""
        for key in ("带 空格", 'quoted"key', r"path\key", "*", "tab\tkey", "line\nkey", "\x7f", "\x80", "\x9f"):
            with self.subTest(key=key):
                with self.assertRaisesRegex(PydanticValidationError, "unsupported JSON field key"):
                    LogFieldRef(raw_name="extend_data", keys=[key])
                with self.assertRaisesRegex(PydanticValidationError, "unsupported JSON field key"):
                    SearchLogsRequest(
                        condition={
                            **self.make_condition().model_dump(),
                            "conditions": [
                                {
                                    "field": {"raw_name": "extend_data", "keys": [key]},
                                    "operator": "eq",
                                    "filters": ["x"],
                                }
                            ],
                        }
                    )

    def test_web_conditions_reject_unqueryable_keys_but_ignore_scalar_subpaths(self):
        """Web 条件复用查询键校验，普通字段误带 keys 仍按旧协议忽略。"""
        payload = {"field": {"raw_name": "extend_data"}, "operator": "eq", "filters": ["x"]}
        for key in ("space key", "\x7f", "\x80", "\x9f"):
            with self.subTest(key=key):
                payload["field"]["keys"] = [key]
                with self.assertRaises(ValidationError) as error:
                    QuerySearchConditionSerializer(data=payload).is_valid(raise_exception=True)
                self.assertEqual(error.exception.STATUS_CODE, 400)
        payload["field"]["raw_name"] = "username"
        serializer = QuerySearchConditionSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        self.assertEqual(serializer.validated_data["field"]["keys"], [])

    def test_extend_data_rejects_literal_dot_in_path_segment(self):
        """点号是跨模块路径分隔符，不能同时作为无转义的字面 key。"""

        with self.assertRaises(PydanticValidationError):
            LogFieldRef(raw_name="extend_data", keys=["a.b"])

    def test_extend_data_rejects_empty_key(self):
        with self.assertRaises(PydanticValidationError):
            LogFieldRef(raw_name="extend_data", keys=[""])

    def test_observed_json_types_are_explicit_enums(self):
        self.assertEqual(JSONValueType.OBJECT, "object")
        self.assertEqual(JSONValueType.NULL, "null")


class TestGetLogFieldMetadataRequest(AIAssistantTestCase):
    """字段探索位置使用完整字段引用，不再隐式绑定 extend_data。"""

    def test_parent_field_accepts_any_visible_json_path(self):
        request = GetLogFieldMetadataRequest(
            condition=self.make_condition(),
            parent_field={"raw_name": "instance_data", "keys": ["风险-详情"]},
        )
        self.assertEqual(request.parent_field.raw_name, "instance_data")
        self.assertEqual(request.parent_field.keys, ["风险-详情"])

    def test_parent_field_rejects_non_json_field_and_empty_key(self):
        with self.assertRaises(PydanticValidationError):
            GetLogFieldMetadataRequest(condition=self.make_condition(), parent_field={"raw_name": "username"})
        with self.assertRaises(PydanticValidationError):
            GetLogFieldMetadataRequest(
                condition=self.make_condition(),
                parent_field={"raw_name": "extend_data", "keys": [""]},
            )


class TestSearchConditionTimeRange(AIAssistantTestCase):
    """检索条件模型统一保证时间顺序，避免调用方重复补充校验。"""

    def test_reversed_time_range_is_rejected_by_schema(self):
        with self.assertRaises(PydanticValidationError):
            SearchCondition(
                scope_id=self.target_system_id,
                start_time="2026-08-14T00:00:00+08:00",
                end_time="2026-08-13T00:00:00+08:00",
            )

    def test_mcp_mixed_offsets_compare_actual_instants(self):
        """入口顺序校验不能把UTC重新解释为本地时间。"""
        valid = dict(scope_id="s1", start_time="2026-09-18T02:00:00+08:00", end_time="2026-09-18T00:00:00Z")
        self.assertEqual(SearchLogsRequest(condition=valid).condition.start_time, valid["start_time"])
        with self.assertRaises(PydanticValidationError):
            SearchLogsRequest(
                condition=dict(scope_id="s1", start_time="2026-09-18T00:00:00Z", end_time="2026-09-18T02:00:00+08:00")
            )


class TestAgentLogToolRequestCostBoundaries(AIAssistantTestCase):
    """三项 Agent 日志工具共享同一组不可放大的请求成本边界。"""

    request_models = (GetLogFieldMetadataRequest, SearchLogsRequest, AggregateLogsRequest)

    def _request_payload(self, model, condition):
        payload = {"condition": condition}
        if model is AggregateLogsRequest:
            payload["metrics"] = [{"id": "count", "type": "COUNT"}]
        return payload

    def _validate_all(self, condition):
        for model in self.request_models:
            with self.subTest(model=model.__name__):
                model.model_validate(self._request_payload(model, condition))

    def _reject_all(self, condition):
        for model in self.request_models:
            with self.subTest(model=model.__name__):
                with self.assertRaises(PydanticValidationError):
                    model.model_validate(self._request_payload(model, condition))

    def _condition(self, **changes):
        payload = self.make_condition().model_dump(mode="json")
        payload.update(changes)
        return payload

    def _condition_with_encoded_size(self, encoded_size):
        filters = [""] * 17
        condition = self._condition(conditions=[self._field_condition(filters=filters)])
        overhead = len(json.dumps(condition, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        remaining = encoded_size - overhead
        for index in range(len(filters)):
            content_bytes = min(16 * 1024 - 2, remaining)
            filters[index] = "x" * content_bytes
            remaining -= content_bytes
        self.assertEqual(remaining, 0)
        return condition

    @staticmethod
    def _field_condition(*, filters=None, keys=None):
        return {
            "field": {"raw_name": "extend_data", "field_type": None, "keys": keys or ["risk"]},
            "operator": "eq",
            "filters": ["value"] if filters is None else filters,
        }

    def test_condition_count_accepts_limit_minus_one_and_limit_but_rejects_plus_one(self):
        for count in (99, 100):
            with self.subTest(count=count):
                self._validate_all(self._condition(conditions=[self._field_condition()] * count))
        self._reject_all(self._condition(conditions=[self._field_condition()] * 101))

    def test_filter_count_accepts_limit_minus_one_and_limit_but_rejects_plus_one(self):
        for count in (999, 1000):
            with self.subTest(count=count):
                self._validate_all(self._condition(conditions=[self._field_condition(filters=["x"] * count)]))
        self._reject_all(self._condition(conditions=[self._field_condition(filters=["x"] * 1001)]))

    def test_filter_values_accept_only_string_integer_and_float(self):
        """复杂 JSON 值没有稳定的 SQL 比较语义，必须在 Agent 协议入口拒绝。"""

        self._validate_all(self._condition(conditions=[self._field_condition(filters=["alice", 1, -2, 3.5])]))
        for value in ({"nested": "value"}, ["nested"], True, None, float("nan"), float("inf")):
            with self.subTest(value=value):
                self._reject_all(self._condition(conditions=[self._field_condition(filters=[value])]))

    def test_single_filter_utf8_size_accepts_limit_minus_one_and_limit_but_rejects_plus_one(self):
        limit = 16 * 1024
        for encoded_size in (limit - 1, limit):
            with self.subTest(encoded_size=encoded_size):
                value = "x" * (encoded_size - len(json.dumps("", ensure_ascii=False).encode("utf-8")))
                self._validate_all(self._condition(conditions=[self._field_condition(filters=[value])]))
        oversized = "中" * ((limit // 3) + 1)
        self._reject_all(self._condition(conditions=[self._field_condition(filters=[oversized])]))

    def test_complete_condition_utf8_size_accepts_limit_minus_one_and_limit_but_rejects_plus_one(self):
        limit = 256 * 1024
        for encoded_size in (limit - 1, limit):
            with self.subTest(encoded_size=encoded_size):
                self._validate_all(self._condition_with_encoded_size(encoded_size))
        self._reject_all(self._condition_with_encoded_size(limit + 1))

    def test_field_key_length_and_depth_boundaries(self):
        for key_length in (127, 128):
            with self.subTest(key_length=key_length):
                self._validate_all(self._condition(conditions=[self._field_condition(keys=["k" * key_length])]))
        self._reject_all(self._condition(conditions=[self._field_condition(keys=["k" * 129])]))

        for depth in (15, 16):
            with self.subTest(depth=depth):
                self._validate_all(self._condition(conditions=[self._field_condition(keys=["level"] * depth)]))
        self._reject_all(self._condition(conditions=[self._field_condition(keys=["level"] * 17)]))

    def test_full_field_path_utf8_size_accepts_limit_minus_one_and_limit_but_rejects_plus_one(self):
        prefix_size = len(b"extend_data.")
        for encoded_size in (1023, 1024):
            with self.subTest(encoded_size=encoded_size):
                keys = ["k" * 128] * 7
                consumed = prefix_size + sum(len(key) for key in keys) + len(keys)
                keys.append("k" * (encoded_size - consumed))
                self._validate_all(self._condition(conditions=[self._field_condition(keys=keys)]))
        keys = ["k" * 128] * 7
        consumed = prefix_size + sum(len(key) for key in keys) + len(keys)
        keys.append("k" * (1025 - consumed))
        self._reject_all(self._condition(conditions=[self._field_condition(keys=keys)]))

    def test_scope_id_length_accepts_limit_minus_one_and_limit_but_rejects_plus_one(self):
        for length in (254, 255):
            with self.subTest(length=length):
                self._validate_all(self._condition(scope_id="s" * length))
        self._reject_all(self._condition(scope_id="s" * 256))

    def test_runtime_configuration_can_tighten_request_limits(self):
        cases = (
            ("AI_LOG_TOOL_MAX_CONDITIONS", 2, self._condition(conditions=[self._field_condition()] * 3)),
            (
                "AI_LOG_TOOL_MAX_FILTERS_PER_CONDITION",
                2,
                self._condition(conditions=[self._field_condition(filters=["a", "b", "c"])]),
            ),
            (
                "AI_LOG_TOOL_MAX_CONDITION_BYTES",
                256,
                self._condition(conditions=[self._field_condition(filters=["x" * 256])]),
            ),
            (
                "AI_LOG_TOOL_MAX_FILTER_BYTES",
                4,
                self._condition(conditions=[self._field_condition(filters=["xxx"])]),
            ),
            (
                "AI_LOG_TOOL_MAX_FIELD_KEY_LENGTH",
                2,
                self._condition(conditions=[self._field_condition(keys=["key"])]),
            ),
            (
                "AI_LOG_TOOL_MAX_FIELD_PATH_DEPTH",
                2,
                self._condition(conditions=[self._field_condition(keys=["a", "b", "c"])]),
            ),
            (
                "AI_LOG_TOOL_MAX_FIELD_PATH_BYTES",
                16,
                self._condition(conditions=[self._field_condition(keys=["abcdef"])]),
            ),
            ("AI_LOG_TOOL_MAX_SCOPE_ID_LENGTH", 2, self._condition(scope_id="sys")),
        )
        for setting_name, limit, condition in cases:
            with self.subTest(setting_name=setting_name):
                with override_settings(**{setting_name: limit}):
                    self._reject_all(condition)

    @override_settings(
        AI_LOG_TOOL_MAX_CONDITIONS=999,
        AI_LOG_TOOL_MAX_FILTERS_PER_CONDITION=9999,
        AI_LOG_TOOL_MAX_CONDITION_BYTES=999999,
        AI_LOG_TOOL_MAX_FILTER_BYTES=999999,
        AI_LOG_TOOL_MAX_FIELD_KEY_LENGTH=999,
        AI_LOG_TOOL_MAX_FIELD_PATH_DEPTH=999,
        AI_LOG_TOOL_MAX_FIELD_PATH_BYTES=9999,
        AI_LOG_TOOL_MAX_SCOPE_ID_LENGTH=999,
    )
    def test_runtime_configuration_cannot_expand_frozen_request_limits(self):
        self._reject_all(self._condition(scope_id="s" * 256))
        self._reject_all(self._condition(conditions=[self._field_condition()] * 101))
        self._reject_all(self._condition(conditions=[self._field_condition(filters=["x"] * 1001)]))
        self._reject_all(self._condition(conditions=[self._field_condition(filters=["x" * (16 * 1024 - 1)])]))
        self._reject_all(self._condition_with_encoded_size(256 * 1024 + 1))
        self._reject_all(self._condition(conditions=[self._field_condition(keys=["x" * 129])]))
        self._reject_all(self._condition(conditions=[self._field_condition(keys=["x"] * 17)]))
        keys = ["k" * 128] * 7
        consumed = len(b"extend_data.") + sum(len(key) for key in keys) + len(keys)
        keys.append("k" * (1025 - consumed))
        self._reject_all(self._condition(conditions=[self._field_condition(keys=keys)]))

    def test_long_log_search_time_range_remains_valid(self):
        self._validate_all(
            self._condition(
                start_time="2020-01-01T00:00:00+08:00",
                end_time="2026-08-29T00:00:00+08:00",
            )
        )


class TestProjectedLogSQLBuilder(AIAssistantTestCase):
    """投影只从已验证的字段引用构造，不接受 SQL 片段。"""

    def _builder(self):
        return ProjectedLogSQLBuilder(
            table="test_rt.doris",
            conditions=[],
            sort_list=[],
            page=2,
            page_size=25,
        )

    def test_builds_projection_from_validated_fields(self):
        sql = self._builder().build_data_sql(
            [
                LogFieldRef(raw_name="username"),
                LogFieldRef(raw_name="extend_data", keys=["ticket", "id"]),
            ]
        )

        self.assertIn("`username`", sql)
        self.assertIn("JSON_EXTRACT_STRING(`extend_data`,'$.ticket.id')", sql)
        self.assertIn("LIMIT 25", sql)
        self.assertIn("OFFSET 25", sql)
        self.assertNotIn("SELECT *", sql)

    def test_unicode_and_single_quote_keys_are_escaped_by_json_sql_builder(self):
        sql = self._builder().build_data_sql([LogFieldRef(raw_name="extend_data", keys=["中文字段", "x'];SELECT1;--"])])

        self.assertIn("中文字段", sql)
        self.assertIn("CONCAT('$.中文字段.\"x',CHAR(39),'];SELECT1;--\"')", sql)
        self.assertNotIn("'$.中文字段.\"x'];SELECT1;--\"'", sql)

    def test_snapshot_projection_and_filter_use_the_same_literal_json_path(self):
        """旧 VARIANT 方括号会误读中括号键、拒绝单引号键，统一使用 JSON 路径。"""
        field = LogFieldRef(raw_name="snapshot_action_info", keys=["bracket[key]", "a'b"])
        builder = ProjectedLogSQLBuilder(
            table="test_rt",
            conditions=[{"field": field.model_dump(), "operator": "isnull", "filters": []}],
            sort_list=[],
            page=1,
            page_size=1,
        )
        sql = builder.build_data_sql([field])
        self.assertEqual(sql.count("JSON_EXTRACT_STRING(CAST(`snapshot_action_info` AS STRING)"), 2)
        self.assertIn("JSON_TYPE(CAST(`snapshot_action_info` AS STRING)", sql)
        self.assertIn("IS NULL", sql)
        self.assertNotIn("`snapshot_action_info`[", sql)

    def test_snapshot_filter_casts_only_subpaths_in_detail_and_count(self):
        builder = self._builder()
        builder.conditions = [
            {"field": {"raw_name": "snapshot_action_info", "keys": ["name"]}, "operator": "eq", "filters": ["view"]}
        ]
        detail = builder.build_data_sql([LogFieldRef(raw_name="snapshot_action_info")])
        self.assertIn("SELECT `snapshot_action_info` FROM", detail)
        for sql in (detail, builder.build_count_sql()):
            self.assertIn("JSON_TYPE(CAST(`snapshot_action_info` AS STRING),'$.name')", sql)
            self.assertIn("JSON_EXTRACT_STRING(CAST(`snapshot_action_info` AS STRING),'$.name')", sql)

    def test_parent_object_sample_preserves_scope_and_escapes_json_path(self):
        """父对象筛选沿用权限和时间条件，特殊子键复用兼容路径表达式。"""
        builder = ProjectedLogSQLBuilder(
            table="test_rt.doris",
            conditions=[
                {"field": {"raw_name": "system_id"}, "operator": "eq", "filters": ["scope"]},
                {"field": {"raw_name": "thedate"}, "operator": "gte", "filters": ["20260901"]},
            ],
            sort_list=[],
            page=2,
            page_size=25,
        )

        sql = builder.build_parent_object_sample_sql(
            [LogFieldRef(raw_name="extend_data"), LogFieldRef(raw_name="system_id")],
            LogFieldRef(raw_name="extend_data", keys=["风险-详情", "a'b"]),
        )

        self.assertIn("`system_id`='scope'", sql)
        self.assertIn("`thedate`>='20260901'", sql)
        self.assertEqual(sql.count("JSON_TYPE(`extend_data`"), 1)
        self.assertEqual(sql.count("JSON_KEYS(`extend_data`"), 1)
        self.assertIn("CONCAT('$.\"风险-详情\".\"a',CHAR(39),'b\"')", sql)
        self.assertTrue(sql.endswith("LIMIT 25"), sql)
        self.assertNotIn("OFFSET", sql)

    def test_rejects_non_field_reference(self):
        with self.assertRaises(TypeError):
            self._builder().build_data_sql(["username"])


class TestLogToolExceptions(AIAssistantTestCase):
    """Agent/MCP 工具异常使用独立且不泄露内部细节的数字码。"""

    def test_codes_statuses_and_messages_are_fixed(self):
        cases = (
            (InvalidLogCondition, "26001", 400),
            (UnsupportedLogField, "26002", 400),
            (UnsupportedAggregation, "26003", 400),
            (SensitiveFieldPermissionDenied, "26004", 403),
            (LogQueryTimeout, "26005", 504),
            (LogQueryFailed, "26006", 502),
            (LogQueryResponseTooLarge, "26007", 413),
        )

        codes = set()
        internal_detail = "SELECT secret FROM logs WHERE token='private'"
        for exception_cls, expected_code, expected_status in cases:
            with self.subTest(exception_cls=exception_cls.__name__):
                exception = exception_cls(message=internal_detail)
                public_code = f"{settings.PLATFORM_CODE}{expected_code}"
                codes.add(exception.code)
                self.assertEqual(exception.code, public_code)
                self.assertEqual(exception.STATUS_CODE, expected_status)
                self.assertEqual(exception.message, str(exception_cls.MESSAGE))
                self.assertNotIn(internal_detail, exception.message)
                self.assertEqual(
                    exception.response_data(),
                    {
                        "result": False,
                        "code": public_code,
                        "message": str(exception_cls.MESSAGE),
                        "data": None,
                    },
                )

        self.assertEqual(len(codes), len(cases))

    def test_module_code_scan_is_limited_to_production_sources(self):
        self.assertEqual(
            PRODUCTION_SOURCE_DIRECTORIES,
            ("api", "apps", "blueking", "core", "services"),
        )
        forbidden_roots = {".venv", "agent", "debug", "evals", "tests"}

        for source_path, _ in _module_code_owners("26"):
            self.assertNotIn(source_path.parts[0], forbidden_roots)

    def test_module_code_26_is_reserved_for_log_tool_exception_hierarchy(self):
        owners = _module_code_owners("26")
        log_tool_hierarchy = _log_tool_exception_hierarchy()
        unrelated_owners = [
            owner for owner in owners if owner[0] != LOG_TOOL_EXCEPTIONS or owner[1] not in log_tool_hierarchy
        ]

        self.assertIn((LOG_TOOL_EXCEPTIONS, "LogToolException"), owners)
        self.assertEqual(unrelated_owners, [])


class TestStatisticsErrors(SimpleTestCase):
    """统计失败需维持稳定领域错误与受控调整建议。"""

    def test_statistics_error_mapping_preserves_codes_and_hides_details(self):
        for name, code, status in (
            ("UnsupportedFieldType", "26008", 400),
            ("StatisticsBudgetExceeded", "26009", 400),
            ("StatisticsResponseTooLarge", "26010", 413),
        ):
            with self.subTest(name=name):
                error = getattr(log_exceptions, name)(message="SELECT secret FROM logs", data={"secret": "token"})
                mapped = map_log_query_error(error)
                self.assertEqual(mapped.code, f"{settings.PLATFORM_CODE}{code}")
                self.assertEqual(mapped.STATUS_CODE, status)
                self.assertNotIn("secret", json.dumps(mapped.response_data(), ensure_ascii=False))

    def test_budget_suggestions_only_expose_safe_interval_and_adjustments(self):
        error = log_exceptions.StatisticsBudgetExceeded(
            suggested_interval="DAY", message="secret", adjustments=["secret"]
        )
        self.assertEqual(
            error.response_data()["data"],
            {"suggested_interval": "DAY", "adjustments": ["缩短查询时间范围", "使用更粗的时间粒度", "减少类别或指标数量"]},
        )
        self.assertIsNone(
            log_exceptions.StatisticsBudgetExceeded(suggested_interval="SELECT secret").response_data()["data"][
                "suggested_interval"
            ]
        )
