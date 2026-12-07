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

import datetime
import sqlite3
import uuid
from types import SimpleNamespace
from unittest import mock

from django.core.cache.backends.locmem import LocMemCache
from django.test import TestCase, override_settings
from requests.exceptions import ReadTimeout

from api.bk_log.default import GetApiPushTailLog, GetCollectorTailLog
from api.bk_log.serializers import (
    CollectorRequestSerializer,
    GetCollectorTailLogResponseSerializer,
)
from api.bk_monitor.constants import BKMONITOR_METRIC_MAX_BATCH_SIZE
from api.bk_monitor.default import ReportMetric
from api.bk_monitor.serializers import (
    REPORT_REQUEST_TIMEOUT_MAX,
    REPORT_REQUEST_TIMEOUT_MIN,
    ReportMetricSerializer,
)
from core import lock as lock_module
from services.web.databus import tasks as tasks_module
from services.web.databus.collector.check.log_flow_sampler import (
    SAMPLE_CUSTOM_TYPES,
    STORAGE_TYPES,
    _to_seconds,
    build_storage_sql,
    get_result_table_id,
    sample_source,
    sample_storage,
)
from services.web.databus.constants import SourcePlatformChoices
from services.web.databus.tasks import (
    LOG_FLOW_CURSOR_CACHE_KEY,
    _build_flow_dimension,
    _build_flow_records,
    _flow_report_timeout,
    _get_flow_cursor,
    _report_flow_metrics,
    _rotate_collectors,
    _set_flow_cursor,
    collector_log_flow_check,
)

API_BK_LOG = "services.web.databus.collector.check.log_flow_sampler.api.bk_log"
API_BK_BASE = "services.web.databus.collector.check.log_flow_sampler.api.bk_base"
REQUEST_LOG_HANDLER = "bk_resource.base.bk_resource_settings.REQUEST_LOG_HANDLER"
SAMPLER_COLLECTOR_PLUGIN = "services.web.databus.collector.check.log_flow_sampler.CollectorPlugin"
SAMPLER_LOGGER = "services.web.databus.collector.check.log_flow_sampler.logger"
SAMPLER_NOW_SECONDS = "services.web.databus.collector.check.log_flow_sampler._now_seconds"
GET_RESULT_TABLE_ID = "services.web.databus.collector.check.log_flow_sampler.get_result_table_id"
TASK_COLLECTOR_CONFIG = "services.web.databus.tasks.CollectorConfig"
TASK_FLOW_CLOCK = "services.web.databus.tasks._flow_clock"
TASK_LOGGER = "services.web.databus.tasks.logger"
TASK_METRIC = "services.web.databus.tasks.Metric"
TASK_SAMPLE_SOURCE = "services.web.databus.tasks.sample_source"
TASK_SAMPLE_STORAGE = "services.web.databus.tasks.sample_storage"

RESULT_TABLE_ID = "2_bklog_app_audit_log"
LEGACY_RESULT_TABLE_ID = "2_bklog_legacy"
DERIVED_RESULT_TABLE_ID = "2_bklog_derived"
V4_BOUND_RESULT_TABLE_ID = "100_bklog_v4_bound"

METRIC_CONFIGURED = {
    "LOG_EXPORT_STATUS_DATA_ID": 1,
    "LOG_EXPORT_STATUS_ACCESS_TOKEN": "token",
}
METRIC_UNCONFIGURED = {
    "LOG_EXPORT_STATUS_DATA_ID": 0,
    "LOG_EXPORT_STATUS_ACCESS_TOKEN": "",
}


class FlowRequestLogHandler:
    """捕获 Resource.__call__ 产生的请求日志，用于断言原始正文没有被记录。"""

    records = []

    def __init__(self, resource_name, start_time, end_time, request_data, response_data):
        self.record_data = {
            "resource_name": resource_name,
            "request_data": request_data,
            "response_data": response_data,
        }

    def record(self):
        self.records.append(self.record_data)


class RequestOnlyTailResource:
    """只暴露 .request()，让 sample_source 仍走真实 Resource 的请求校验链。"""

    def __init__(self, resource):
        self.resource = resource

    def request(self, **kwargs):
        return self.resource.request(**kwargs)


def make_tail_payload(raw_body, receive_time=1794556274):
    """构造含有效 origin.time 与原始审计正文的合成 tail 响应。"""
    return [{"origin": {"time": receive_time, "items": [{"data": raw_body}]}, "start_time": 1794556000}]


def make_collector(
    collector_config_id=2178,
    collector_plugin_id=321,
    system_id="bk_audit",
    bk_data_id=1001,
    custom_type="log",
    source_platform="bk_log",
):
    """构造一个轻量采集项桩，仅暴露采样/SQL/维度用到的属性。"""
    return SimpleNamespace(
        collector_config_id=collector_config_id,
        collector_plugin_id=collector_plugin_id,
        system_id=system_id,
        bk_data_id=bk_data_id,
        custom_type=custom_type,
        source_platform=source_platform,
    )


def make_plugin(
    bkbase_table_id=LEGACY_RESULT_TABLE_ID,
    result_table_id=DERIVED_RESULT_TABLE_ID,
    bkbase_v4_resources=None,
):
    return SimpleNamespace(
        bkbase_table_id=bkbase_table_id,
        result_table_id=result_table_id,
        bkbase_v4_resources=bkbase_v4_resources or {},
    )


def reported_records(mock_metric):
    """汇总分批上报调用中的 records。"""
    records = []
    for call in mock_metric.call_args_list:
        records.extend(call.kwargs.get("records", []))
    return records


def fake_clock(*values):
    """按序提供时钟值，耗尽后重复最后一个值，避免内部多取一次时钟就抛 StopIteration。"""
    iterator = iter(values)
    last = values[-1]
    return lambda: next(iterator, last)


class FlowCacheIsolationMixin:
    """lock 与分片游标都走 Django cache；测试替换成本地内存缓存，不依赖真实 Redis 或残留锁键。"""

    def setUp(self):
        super().setUp()
        # LocMemCache 按 name 在类级字典共享存储，同名实例会跨用例串数据：
        # 上一个用例写入的游标 0 会让下一个用例把「无缓存」误判成「有缓存」。
        # 每个用例使用独立 name，保证锁与游标都从空缓存开始。
        suffix = uuid.uuid4().hex
        self._orig_lock_cache = lock_module.cache
        self._orig_tasks_cache = tasks_module.cache
        lock_module.cache = LocMemCache(f"log-flow-lock-tests-{suffix}", {})
        tasks_module.cache = LocMemCache(f"log-flow-cursor-tests-{suffix}", {})
        self.flow_cache = tasks_module.cache

    def tearDown(self):
        lock_module.cache = self._orig_lock_cache
        tasks_module.cache = self._orig_tasks_cache
        super().tearDown()


class SamplerConstantsTests(TestCase):
    def test_first_phase_covers_log_and_otlp_log_only(self):
        self.assertEqual(SAMPLE_CUSTOM_TYPES, ("log", "otlp_log"))

    def test_first_phase_storage_is_doris_only(self):
        self.assertEqual(STORAGE_TYPES, ("doris",))


class ToSecondsTests(TestCase):
    def test_int_passthrough(self):
        self.assertEqual(_to_seconds(1794556274), 1794556274)

    def test_str_passthrough(self):
        self.assertEqual(_to_seconds("1794556274"), 1794556274)

    def test_millisecond_downgrade(self):
        self.assertEqual(_to_seconds(1794556274000), 1794556274)

    def test_none_and_empty(self):
        self.assertIsNone(_to_seconds(None))
        self.assertIsNone(_to_seconds(""))

    def test_invalid_string(self):
        self.assertIsNone(_to_seconds("abc"))


class GetResultTableIdTests(TestCase):
    @override_settings(BKBASE_API_VERSION="v3")
    @mock.patch(SAMPLER_COLLECTOR_PLUGIN)
    def test_v3_uses_bkbase_table_id(self, mock_plugin):
        mock_plugin.objects.filter.return_value.first.return_value = make_plugin()
        collector = make_collector(collector_plugin_id=321)

        self.assertEqual(get_result_table_id(collector), LEGACY_RESULT_TABLE_ID)
        mock_plugin.objects.filter.assert_called_once_with(collector_plugin_id=321)

    @override_settings(BKBASE_API_VERSION="v4")
    @mock.patch(SAMPLER_COLLECTOR_PLUGIN)
    def test_v4_uses_saved_table_not_v4_binding(self, mock_plugin):
        """全量 V4 直接读插件保存的表 ID"""
        plugin = make_plugin(bkbase_v4_resources={"result_table_id": V4_BOUND_RESULT_TABLE_ID, "ready": True})
        mock_plugin.objects.filter.return_value.first.return_value = plugin
        collector = make_collector(collector_plugin_id=321)

        self.assertEqual(get_result_table_id(collector), LEGACY_RESULT_TABLE_ID)
        self.assertNotEqual(get_result_table_id(collector), V4_BOUND_RESULT_TABLE_ID)
        self.assertNotEqual(get_result_table_id(collector), DERIVED_RESULT_TABLE_ID)
        mock_plugin.objects.filter.assert_called_with(collector_plugin_id=321)

    @override_settings(BKBASE_API_VERSION="v4")
    @mock.patch(SAMPLER_COLLECTOR_PLUGIN)
    def test_unready_v4_binding_still_returns_saved_table(self, mock_plugin):
        plugin = make_plugin(bkbase_v4_resources={"result_table_id": V4_BOUND_RESULT_TABLE_ID, "ready": False})
        mock_plugin.objects.filter.return_value.first.return_value = plugin

        self.assertEqual(get_result_table_id(make_collector()), LEGACY_RESULT_TABLE_ID)

    @override_settings(BKBASE_API_VERSION="v4")
    @mock.patch(SAMPLER_COLLECTOR_PLUGIN)
    def test_empty_v4_binding_still_returns_saved_table(self, mock_plugin):
        mock_plugin.objects.filter.return_value.first.return_value = make_plugin(bkbase_v4_resources={})

        self.assertEqual(get_result_table_id(make_collector()), LEGACY_RESULT_TABLE_ID)

    @override_settings(BKBASE_API_VERSION="v4")
    @mock.patch(SAMPLER_COLLECTOR_PLUGIN)
    @mock.patch(SAMPLER_LOGGER)
    def test_missing_saved_table_returns_none_and_warns(self, mock_logger, mock_plugin):
        mock_plugin.objects.filter.return_value.first.return_value = make_plugin(bkbase_table_id=None)

        self.assertIsNone(get_result_table_id(make_collector()))
        mock_logger.warning.assert_called_once()
        self.assertIn("[LogFlowStorageMissingTableID]", mock_logger.warning.call_args.args[0])

    @mock.patch(SAMPLER_COLLECTOR_PLUGIN)
    def test_missing_plugin_returns_none(self, mock_plugin):
        mock_plugin.objects.filter.return_value.first.return_value = None

        self.assertIsNone(get_result_table_id(make_collector()))


class BuildStorageSqlTests(TestCase):
    def test_normal_sql(self):
        collector = make_collector()
        sql = build_storage_sql(collector, RESULT_TABLE_ID)
        self.assertIsNotNone(sql)
        self.assertIn("max(bk_receive_time) AS m", sql)
        self.assertIn(RESULT_TABLE_ID, sql)
        self.assertIn("collector_config_id = 2178", sql)
        # thedate 用 Python 算出的整型字面量（含两端共 N 个分区日）
        self.assertRegex(sql, r"thedate >= \d{8}")
        self.assertRegex(sql, r"thedate <= \d{8}")

    def test_invalid_table_id_returns_none(self):
        self.assertIsNone(build_storage_sql(make_collector(), "bad;table"))
        self.assertIsNone(build_storage_sql(make_collector(), ""))

    def test_multi_segment_table_id_is_rejected(self):
        """多段标识符裸拼进 FROM 的 SQL 语义未经验证，应走 InvalidTable 日志而非静默放行。"""
        self.assertIsNone(build_storage_sql(make_collector(), "tenant.ns.2_bklog_app_audit_log"))
        self.assertIsNone(build_storage_sql(make_collector(), "2-bklog.app"))

    def test_sql_metacharacters_still_rejected(self):
        for table_id in ("bad;table", "bad table", "bad--table", "bad.table;drop", "bad'table"):
            self.assertIsNone(build_storage_sql(make_collector(), table_id))

    @override_settings(LOG_FLOW_STORAGE_LOOKBACK_DAYS=7)
    def test_cutoff_is_7_partition_days_including_today(self):
        now = datetime.datetime(2026, 11, 27, 12, 0, 0)
        sql = build_storage_sql(make_collector(), RESULT_TABLE_ID, now=now)
        # 11/21~11/27 共 7 个分区日，两端都必须命中
        self.assertIn("thedate >= 20261121", sql)
        self.assertIn("thedate <= 20261127", sql)

    @override_settings(LOG_FLOW_STORAGE_LOOKBACK_DAYS=7, USE_TZ=True, TIME_ZONE="Asia/Shanghai")
    def test_aware_utc_clock_uses_project_timezone_partition_day(self):
        """UTC 18:00 对应北京时间次日凌晨，窗口两端必须按项目时区而非容器时区计算。"""
        now = datetime.datetime(2026, 11, 29, 18, 0, 0, tzinfo=datetime.timezone.utc)
        sql = build_storage_sql(make_collector(), RESULT_TABLE_ID, now=now)
        # 北京时间 11/30，含今天共 7 个分区日 -> 窗口 11/24~11/30
        self.assertIn("thedate >= 20261124", sql)
        self.assertIn("thedate <= 20261130", sql)

    @override_settings(LOG_FLOW_STORAGE_LOOKBACK_DAYS=1)
    def test_cutoff_single_partition_is_today(self):
        now = datetime.datetime(2026, 11, 27, 12, 0, 0)
        sql = build_storage_sql(make_collector(), RESULT_TABLE_ID, now=now)
        self.assertIn("thedate >= 20261127", sql)
        self.assertIn("thedate <= 20261127", sql)

    @override_settings(LOG_FLOW_STORAGE_LOOKBACK_DAYS=7)
    def test_sql_excludes_future_partition_with_synthetic_rows(self):
        """用合成数据真正执行 SQL，确认未来分区不会污染 MAX。"""
        now = datetime.datetime(2026, 11, 27, 12, 0, 0)
        table_id = "synthetic_flow"
        sql = build_storage_sql(make_collector(), table_id, now=now)
        assert sql is not None
        self.assertIn("thedate >= 20261121", sql)
        self.assertIn("thedate <= 20261127", sql)

        conn = sqlite3.connect(":memory:")
        self.addCleanup(conn.close)
        conn.execute(f"CREATE TABLE {table_id} (collector_config_id INTEGER, thedate INTEGER, bk_receive_time INTEGER)")
        conn.executemany(
            f"INSERT INTO {table_id} VALUES (?, ?, ?)",
            [
                (2178, 20261120, 999),  # 窗口外：过旧
                (2178, 20261121, 100),  # 下界
                (2178, 20261127, 300),  # 上界
                (2178, 20261128, 999),  # 未来分区
                (2179, 20261127, 888),  # 其他采集项
            ],
        )

        self.assertEqual(conn.execute(sql).fetchone()[0], 300)
        # 还原 review 中的旧 SQL（只有下界），未来分区会被取到，验证测试确实能捕获该回归
        outdated_sql = sql.replace(" AND thedate <= 20261127", "")
        self.assertEqual(conn.execute(outdated_sql).fetchone()[0], 999)


class SampleSourceTests(TestCase):
    @mock.patch(SAMPLER_NOW_SECONDS, return_value=1794556400)
    @mock.patch(f"{API_BK_LOG}.get_collector_tail_log.request")
    def test_tail_ok(self, mock_tail, _mock_now):
        T = 1794556370
        mock_tail.return_value = [
            {
                "origin": {"time": T, "datetime": "2026-11-13 15:51:14"},
                "start_time": 1794556000,
                "time": 1794556000,
                "dtEventTimeStamp": 1794556000,
            }
        ]
        collector = make_collector()
        result = sample_source(collector)
        self.assertEqual(result["query_ok"], 1)
        self.assertEqual(result["receive_time"], T)
        self.assertEqual(result["age_seconds"], 30)

    @mock.patch(f"{API_BK_LOG}.get_collector_tail_log.request")
    def test_tail_empty(self, mock_tail):
        mock_tail.return_value = []
        result = sample_source(make_collector())
        self.assertEqual(result["query_ok"], 1)
        self.assertIsNone(result["receive_time"])
        self.assertIsNone(result["age_seconds"])

    @mock.patch(f"{API_BK_LOG}.get_collector_tail_log.request")
    def test_tail_raises(self, mock_tail):
        mock_tail.side_effect = RuntimeError("boom")
        result = sample_source(make_collector())
        self.assertEqual(result["query_ok"], 0)
        self.assertIsNone(result["receive_time"])
        self.assertIsNone(result["age_seconds"])

    @mock.patch(f"{API_BK_LOG}.get_collector_tail_log.request")
    def test_tail_millisecond(self, mock_tail):
        mock_tail.return_value = [{"origin": {"time": 1794556370000}}]
        result = sample_source(make_collector())
        self.assertEqual(result["receive_time"], 1794556370)

    @mock.patch(f"{API_BK_LOG}.get_collector_tail_log.request")
    def test_tail_unordered_uses_max_valid_origin_time(self, mock_tail):
        mock_tail.return_value = [
            {"origin": {"time": 1794556370}},
            {"origin": {"time": "abc"}},
            {"origin": {"time": None}},
            {"origin": {"time": 0}},
            {"origin": {"time": 1794556400}},
        ]
        result = sample_source(make_collector())
        self.assertEqual(result["query_ok"], 1)
        self.assertEqual(result["receive_time"], 1794556400)

    @mock.patch(f"{API_BK_LOG}.get_collector_tail_log.request")
    def test_no_valid_origin_time_keeps_query_ok(self, mock_tail):
        mock_tail.return_value = [
            {"origin": {"datetime": "2026-11-13 15:51:14"}},
            {"start_time": 1794556400, "time": 1794556400, "dtEventTimeStamp": 1794556400},
        ]
        result = sample_source(make_collector())
        self.assertEqual(result["query_ok"], 1)
        self.assertIsNone(result["receive_time"])
        self.assertIsNone(result["age_seconds"])

    def test_log_and_otlp_log_use_matching_tail_api(self):
        T = 1794556370
        with (
            mock.patch(SAMPLER_NOW_SECONDS, return_value=1794556400),
            mock.patch(f"{API_BK_LOG}.get_collector_tail_log.request") as mock_tail,
            mock.patch(f"{API_BK_LOG}.get_api_push_tail_log.request") as mock_api_push,
        ):
            mock_tail.return_value = [{"origin": {"time": T}}]
            mock_api_push.return_value = [{"origin": {"time": T + 10}}]

            log_result = sample_source(make_collector(custom_type="log"))
            otlp_result = sample_source(make_collector(custom_type="otlp_log"))

            self.assertEqual(log_result["receive_time"], T)
            self.assertEqual(otlp_result["receive_time"], T + 10)
            mock_tail.assert_called_once_with(collector_config_id=2178)
            mock_api_push.assert_called_once_with(collector_config_id=2178)

    @mock.patch(f"{API_BK_LOG}.get_collector_tail_log.request")
    def test_tail_uses_round_budget_as_http_timeout(self, mock_tail):
        """预算必须下发给 tail 查询。"""
        mock_tail.return_value = []
        result = sample_source(make_collector(), timeout=0.5)
        self.assertEqual(result["query_ok"], 1)
        mock_tail.assert_called_once_with(collector_config_id=2178, request_timeout=0.5)

    @mock.patch(f"{API_BK_LOG}.get_collector_tail_log.request")
    def test_zero_budget_skips_tail_query(self, mock_tail):
        self.assertEqual(sample_source(make_collector(), timeout=0)["query_ok"], 0)
        mock_tail.assert_not_called()

    def test_no_valid_origin_time_log_does_not_include_tail_payload(self):
        raw_body = "sensitive audit body"
        with (
            mock.patch(f"{API_BK_LOG}.get_collector_tail_log.request") as mock_tail,
            mock.patch(SAMPLER_LOGGER) as mock_logger,
        ):
            mock_tail.return_value = [{"origin": {"data": raw_body}, "start_time": 1794556400}]
            sample_source(make_collector())

            mock_logger.warning.assert_called_once()
            call_args = mock_logger.warning.call_args
            self.assertNotIn(raw_body, repr(call_args))
            self.assertIn(1, call_args.args)
            self.assertIn("missing or invalid origin.time", call_args.args)


class SampleSourceRequestLogTests(TestCase):
    """水位采样必须绕过 SDK 的 ResourceRequestLog，避免原始审计正文进入应用日志。"""

    def setUp(self):
        super().setUp()
        FlowRequestLogHandler.records.clear()

    def test_log_tail_request_does_not_record_response_body(self):
        raw_body = "sensitive audit body for log collector"
        payload = make_tail_payload(raw_body)
        resource = GetCollectorTailLog()
        # __call__ 会新建实例，需在类上打桩，避免真实 HTTP 连接。
        with (
            mock.patch.object(type(resource), "perform_request", return_value=payload) as mock_perform,
            mock.patch(REQUEST_LOG_HANDLER, FlowRequestLogHandler),
        ):
            # 对照：__call__ 会记录含正文的 ResponseData；同一资源改走 .request() 后不应再记录。
            resource(collector_config_id=2178, request_timeout=0.5)
            self.assertEqual(len(FlowRequestLogHandler.records), 1)
            self.assertIn(raw_body, repr(FlowRequestLogHandler.records))

            FlowRequestLogHandler.records.clear()
            with mock.patch(f"{API_BK_LOG}.get_collector_tail_log", RequestOnlyTailResource(resource)):
                result = sample_source(make_collector(custom_type="log"), timeout=0.5)

        self.assertEqual(FlowRequestLogHandler.records, [])
        self.assertNotIn(raw_body, repr(FlowRequestLogHandler.records))
        self.assertEqual(mock_perform.call_count, 2)
        self.assertEqual(result["query_ok"], 1)
        self.assertEqual(result["receive_time"], 1794556274)

    def test_api_push_tail_request_does_not_record_response_body(self):
        raw_body = "sensitive audit body for api push"
        payload = make_tail_payload(raw_body, receive_time=1794556284)
        resource = GetApiPushTailLog()
        # __call__ 会新建实例，需在类上打桩，避免真实 HTTP 连接。
        with (
            mock.patch.object(type(resource), "perform_request", return_value=payload) as mock_perform,
            mock.patch(REQUEST_LOG_HANDLER, FlowRequestLogHandler),
        ):
            resource(collector_config_id=2178, request_timeout=0.5)
            self.assertEqual(len(FlowRequestLogHandler.records), 1)
            self.assertIn(raw_body, repr(FlowRequestLogHandler.records))

            FlowRequestLogHandler.records.clear()
            with mock.patch(f"{API_BK_LOG}.get_api_push_tail_log", RequestOnlyTailResource(resource)):
                result = sample_source(make_collector(custom_type="otlp_log"), timeout=0.5)

        self.assertEqual(FlowRequestLogHandler.records, [])
        self.assertNotIn(raw_body, repr(FlowRequestLogHandler.records))
        self.assertEqual(mock_perform.call_count, 2)
        self.assertEqual(result["query_ok"], 1)
        self.assertEqual(result["receive_time"], 1794556284)


class SampleStorageTests(TestCase):
    @override_settings(LOG_FLOW_STORAGE_QUERY_TIMEOUT=25)
    def test_storage_ok_with_lag(self):
        T2 = 1794556310
        with (
            mock.patch(GET_RESULT_TABLE_ID, return_value=RESULT_TABLE_ID) as mock_get_rt,
            mock.patch(f"{API_BK_BASE}.query_sync") as mock_qs,
        ):
            mock_qs.return_value = {"list": [{"m": T2}]}
            collector = make_collector()
            result = sample_storage(collector, "doris")

            self.assertEqual(result["query_ok"], 1)
            self.assertEqual(result["has_watermark"], 1)
            self.assertEqual(result["receive_time"], T2)
            mock_get_rt.assert_called_once_with(collector)
            call_kwargs = mock_qs.call_args.kwargs
            self.assertEqual(call_kwargs["prefer_storage"], "doris")
            self.assertEqual(call_kwargs["request_timeout"], 25)
            self.assertIn(RESULT_TABLE_ID, call_kwargs["sql"])

    @override_settings(LOG_FLOW_STORAGE_QUERY_TIMEOUT=25)
    def test_storage_timeout_is_bounded_by_round_budget(self):
        """Doris 预算取固定上限与剩余时间的较小值。"""
        with (
            mock.patch(GET_RESULT_TABLE_ID, return_value=RESULT_TABLE_ID),
            mock.patch(f"{API_BK_BASE}.query_sync", return_value={"list": [{"m": 1794556310}]}) as mock_qs,
        ):
            sample_storage(make_collector(), "doris", timeout=2)
            self.assertEqual(mock_qs.call_args.kwargs["request_timeout"], 2.0)
            sample_storage(make_collector(), "doris", timeout=60)
            self.assertEqual(mock_qs.call_args.kwargs["request_timeout"], 25.0)
            mock_qs.reset_mock()
            result = sample_storage(make_collector(), "doris", timeout=0)
            self.assertEqual(result["query_ok"], 0)
            mock_qs.assert_not_called()

    def test_storage_no_watermark(self):
        with (
            mock.patch(GET_RESULT_TABLE_ID, return_value=RESULT_TABLE_ID),
            mock.patch(f"{API_BK_BASE}.query_sync") as mock_qs,
        ):
            mock_qs.return_value = {"list": [{"m": None}]}
            result = sample_storage(make_collector(), "doris")
            self.assertEqual(result["query_ok"], 1)
            self.assertEqual(result["has_watermark"], 0)
            self.assertIsNone(result["receive_time"])

    def test_zero_or_negative_watermark_is_treated_as_missing(self):
        """max(bk_receive_time)=0 不是有效水位，否则 lag 会变成数十年级假告警。"""
        for value in (0, -1):
            with (
                mock.patch(GET_RESULT_TABLE_ID, return_value=RESULT_TABLE_ID),
                mock.patch(f"{API_BK_BASE}.query_sync") as mock_qs,
            ):
                mock_qs.return_value = {"list": [{"m": value}]}
                result = sample_storage(make_collector(), "doris")
                self.assertEqual(result["query_ok"], 1)
                self.assertEqual(result["has_watermark"], 0)
                self.assertIsNone(result["receive_time"])

    def test_storage_raises(self):
        with (
            mock.patch(GET_RESULT_TABLE_ID, return_value=RESULT_TABLE_ID),
            mock.patch(f"{API_BK_BASE}.query_sync") as mock_qs,
        ):
            mock_qs.side_effect = RuntimeError("boom")
            result = sample_storage(make_collector(), "doris")
            self.assertEqual(result["query_ok"], 0)
            self.assertEqual(result["has_watermark"], 0)
            self.assertIsNone(result["receive_time"])

    def test_invalid_table_no_query_called(self):
        with (
            mock.patch(GET_RESULT_TABLE_ID, return_value="bad table"),
            mock.patch(f"{API_BK_BASE}.query_sync") as mock_qs,
        ):
            result = sample_storage(make_collector(), "doris")
            self.assertEqual(result["query_ok"], 0)
            mock_qs.assert_not_called()

    def test_missing_plugin_no_query_called(self):
        with (
            mock.patch(GET_RESULT_TABLE_ID, return_value=None),
            mock.patch(f"{API_BK_BASE}.query_sync") as mock_qs,
        ):
            result = sample_storage(make_collector(), "doris")
            self.assertEqual(result["query_ok"], 0)
            mock_qs.assert_not_called()

    def test_unsupported_storage_type_no_query_called(self):
        with (
            mock.patch(GET_RESULT_TABLE_ID, return_value=RESULT_TABLE_ID),
            mock.patch(f"{API_BK_BASE}.query_sync") as mock_qs,
        ):
            result = sample_storage(make_collector(), "hdfs")
            self.assertEqual(result["query_ok"], 0)
            self.assertEqual(result["has_watermark"], 0)
            mock_qs.assert_not_called()


class BuildFlowRecordsTests(TestCase):
    def test_negative_lag_reported_as_is(self):
        collector = make_collector()
        source = {"query_ok": 1, "receive_time": 1794556370, "age_seconds": 30}
        storage = {"query_ok": 1, "has_watermark": 1, "receive_time": 1794556400}
        records = _build_flow_records(collector, source, "doris", storage)
        metrics = records[0]["metrics"]
        self.assertEqual(metrics["log_collect_lag_seconds"], 1794556370 - 1794556400)
        self.assertEqual(metrics["log_collect_lag_source_receive_time"], 1794556370)
        self.assertEqual(records[0]["dimension"]["storage_type"], "doris")

    def test_no_storage_watermark_no_lag(self):
        collector = make_collector()
        source = {"query_ok": 1, "receive_time": 1794556370, "age_seconds": 30}
        storage = {"query_ok": 1, "has_watermark": 0, "receive_time": None}
        records = _build_flow_records(collector, source, "doris", storage)
        metrics = records[0]["metrics"]
        self.assertNotIn("log_collect_lag_seconds", metrics)
        self.assertNotIn("log_collect_storage_receive_time", metrics)

    def test_lag_requires_both_queries_ok(self):
        collector = make_collector()
        storage = {"query_ok": 1, "has_watermark": 1, "receive_time": 1794556310}
        source_failed = {"query_ok": 0, "receive_time": 1794556370, "age_seconds": 30}
        records = _build_flow_records(collector, source_failed, "doris", storage)
        self.assertNotIn("log_collect_lag_seconds", records[0]["metrics"])

        source_ok = {"query_ok": 1, "receive_time": 1794556370, "age_seconds": 30}
        storage_failed = {"query_ok": 0, "has_watermark": 0, "receive_time": 1794556310}
        records = _build_flow_records(collector, source_ok, "doris", storage_failed)
        self.assertNotIn("log_collect_lag_seconds", records[0]["metrics"])

    def test_bk_data_id_none_dimension_empty(self):
        collector = make_collector(bk_data_id=None)
        dimension = _build_flow_dimension(collector)
        self.assertEqual(dimension["bk_data_id"], "")
        self.assertEqual(dimension["collector_config_id"], "2178")


class CollectorLogFlowCheckTests(FlowCacheIsolationMixin, TestCase):
    """整轮任务：覆盖采样范围、Doris-only、缺值不补 0、分批上报与预算保护。"""

    @override_settings(**METRIC_CONFIGURED)
    def test_full_round_record_count_and_isolation(self):
        collector = make_collector()
        source = {"query_ok": 1, "receive_time": 1794556370, "age_seconds": 30}
        doris = {"query_ok": 1, "has_watermark": 1, "receive_time": 1794556310}

        with (
            mock.patch(TASK_COLLECTOR_CONFIG) as mock_model,
            mock.patch(TASK_SAMPLE_SOURCE, return_value=source) as mock_src,
            mock.patch(TASK_SAMPLE_STORAGE, return_value=doris) as mock_st,
            mock.patch(TASK_METRIC) as mock_metric,
        ):
            mock_model.objects.filter.return_value = [collector]
            collector_log_flow_check()

            mock_model.objects.filter.assert_called_once_with(
                source_platform=SourcePlatformChoices.BKLOG.value,
                custom_type__in=SAMPLE_CUSTOM_TYPES,
            )
            self.assertEqual(mock_src.call_count, 1)
            self.assertEqual(mock_st.call_count, len(STORAGE_TYPES))
            called_types = [call.args[1] for call in mock_st.call_args_list]
            self.assertEqual(called_types, list(STORAGE_TYPES))

            # 1 个采集项：1 次分批上报（源端 + Doris）+ 1 次心跳
            self.assertEqual(mock_metric.call_count, 2)
            built = reported_records(mock_metric)
            self.assertEqual(len(built), 3)
            source_record = next(r for r in built if "log_collect_source_query_ok" in r["metrics"])
            self.assertEqual(
                source_record["metrics"],
                {
                    "log_collect_source_query_ok": 1,
                    "log_collect_source_receive_time": 1794556370,
                    "log_collect_source_age_seconds": 30,
                },
            )
            heartbeat = next(r for r in built if "log_collect_check_heartbeat" in r["metrics"])
            self.assertEqual(heartbeat["metrics"]["log_collect_collector_skipped"], 0)

    @override_settings(**METRIC_CONFIGURED)
    def test_no_watermark_keeps_query_ok_and_omits_metrics(self):
        collector = make_collector()
        source = {"query_ok": 1, "receive_time": None, "age_seconds": None}
        doris = {"query_ok": 1, "has_watermark": 0, "receive_time": None}

        with (
            mock.patch(TASK_COLLECTOR_CONFIG) as mock_model,
            mock.patch(TASK_SAMPLE_SOURCE, return_value=source),
            mock.patch(TASK_SAMPLE_STORAGE, return_value=doris),
            mock.patch(TASK_METRIC) as mock_metric,
        ):
            mock_model.objects.filter.return_value = [collector]
            collector_log_flow_check()

            built = reported_records(mock_metric)
            source_record = next(r for r in built if "log_collect_source_query_ok" in r["metrics"])
            storage_record = next(r for r in built if "storage_type" in r["dimension"])
            self.assertEqual(source_record["metrics"], {"log_collect_source_query_ok": 1})
            self.assertEqual(
                storage_record["metrics"],
                {
                    "log_collect_storage_query_ok": 1,
                    "log_collect_storage_has_watermark": 0,
                },
            )

    @override_settings(**METRIC_UNCONFIGURED)
    def test_metric_skipped_when_unconfigured(self):
        collector = make_collector()
        source = {"query_ok": 0, "receive_time": None, "age_seconds": None}
        doris = {"query_ok": 0, "has_watermark": 0, "receive_time": None}
        with (
            mock.patch(TASK_COLLECTOR_CONFIG) as mock_model,
            mock.patch(TASK_SAMPLE_SOURCE, return_value=source),
            mock.patch(TASK_SAMPLE_STORAGE, return_value=doris),
            mock.patch(TASK_METRIC) as mock_metric,
            mock.patch(TASK_LOGGER) as mock_logger,
        ):
            mock_model.objects.filter.return_value = [collector]
            collector_log_flow_check()
            mock_logger.warning.assert_any_call("[CollectorLogFlowCheck] metric skipped, data_id/access_token unset")
            mock_metric.assert_not_called()

    @override_settings(**METRIC_CONFIGURED)
    def test_two_collectors_record_count(self):
        c1 = make_collector(collector_config_id=2178)
        c2 = make_collector(collector_config_id=2179)
        source = {"query_ok": 1, "receive_time": 1794556370, "age_seconds": 30}
        storage = {"query_ok": 1, "has_watermark": 1, "receive_time": 1794556310}
        with (
            mock.patch(TASK_COLLECTOR_CONFIG) as mock_model,
            mock.patch(TASK_SAMPLE_SOURCE, return_value=source),
            mock.patch(TASK_SAMPLE_STORAGE, return_value=storage) as mock_st,
            mock.patch(TASK_METRIC) as mock_metric,
        ):
            mock_model.objects.filter.return_value = [c1, c2]
            collector_log_flow_check()
            self.assertEqual(mock_metric.call_count, 3)
            self.assertEqual(mock_st.call_count, 2)
            built = reported_records(mock_metric)
            # 2 次分批上报（每次 2 条）+ 1 次心跳 = 5
            self.assertEqual(len(built), 5)

    @override_settings(**METRIC_CONFIGURED)
    def test_log_and_otlp_log_collectors_enter_round(self):
        c1 = make_collector(collector_config_id=2178, custom_type="log")
        c2 = make_collector(collector_config_id=2179, custom_type="otlp_log")
        source = {"query_ok": 1, "receive_time": 1794556370, "age_seconds": 30}
        storage = {"query_ok": 1, "has_watermark": 1, "receive_time": 1794556310}
        with (
            mock.patch(TASK_COLLECTOR_CONFIG) as mock_model,
            mock.patch(TASK_SAMPLE_SOURCE, return_value=source) as mock_src,
            mock.patch(TASK_SAMPLE_STORAGE, return_value=storage),
            mock.patch(TASK_METRIC) as mock_metric,
        ):
            mock_model.objects.filter.return_value = [c1, c2]
            collector_log_flow_check()

            mock_model.objects.filter.assert_called_once_with(
                source_platform=SourcePlatformChoices.BKLOG.value,
                custom_type__in=SAMPLE_CUSTOM_TYPES,
            )
            self.assertEqual(mock_src.call_count, 2)
            built = reported_records(mock_metric)
            self.assertEqual(len(built), 5)
            heartbeat = next(r for r in built if "log_collect_check_heartbeat" in r["metrics"])
            self.assertEqual(heartbeat["metrics"]["log_collect_collector_total"], 2)
            self.assertEqual(heartbeat["metrics"]["log_collect_collector_skipped"], 0)

    @override_settings(**METRIC_CONFIGURED)
    def test_first_phase_only_doris_is_sampled_and_reported(self):
        """HDFS 已按本轮范围移出；断言只查 Doris 且整轮独立完成采样与上报，不再假装覆盖 HDFS 卡住。"""
        collector = make_collector()
        source = {"query_ok": 1, "receive_time": 1794556370, "age_seconds": 30}
        doris = {"query_ok": 1, "has_watermark": 1, "receive_time": 1794556310}

        def fake_sample_storage(_collector, _storage_type, **_kwargs):
            return doris

        with (
            mock.patch(TASK_COLLECTOR_CONFIG) as mock_model,
            mock.patch(TASK_SAMPLE_SOURCE, return_value=source),
            mock.patch(TASK_SAMPLE_STORAGE, side_effect=fake_sample_storage) as mock_st,
            mock.patch(TASK_METRIC) as mock_metric,
        ):
            mock_model.objects.filter.return_value = [collector]
            collector_log_flow_check()

            called_types = [call.args[1] for call in mock_st.call_args_list]
            self.assertEqual(called_types, ["doris"])
            self.assertEqual(mock_metric.call_count, 2)
            heartbeat = next(r for r in reported_records(mock_metric) if "log_collect_check_heartbeat" in r["metrics"])
            self.assertEqual(heartbeat["metrics"]["log_collect_collector_skipped"], 0)

    @override_settings(**METRIC_CONFIGURED)
    def test_source_failure_continues_round(self):
        c1 = make_collector(collector_config_id=2178)
        c2 = make_collector(collector_config_id=2179)
        source = {"query_ok": 1, "receive_time": 1794556370, "age_seconds": 30}
        storage = {"query_ok": 1, "has_watermark": 1, "receive_time": 1794556310}
        with (
            mock.patch(TASK_COLLECTOR_CONFIG) as mock_model,
            mock.patch(TASK_SAMPLE_SOURCE, side_effect=[RuntimeError("boom"), source]),
            mock.patch(TASK_SAMPLE_STORAGE, return_value=storage),
            mock.patch(TASK_METRIC) as mock_metric,
        ):
            mock_model.objects.filter.return_value = [c1, c2]
            collector_log_flow_check()

            built = reported_records(mock_metric)
            heartbeat = next(r for r in built if "log_collect_check_heartbeat" in r["metrics"])
            self.assertEqual(heartbeat["metrics"]["log_collect_collector_total"], 2)
            self.assertEqual(heartbeat["metrics"]["log_collect_collector_failed"], 1)
            self.assertEqual(heartbeat["metrics"]["log_collect_collector_skipped"], 0)
            # 失败项不产生源端/存储记录；成功项 2 条 + 心跳 1 条 = 3
            self.assertEqual(len(built), 3)

    @override_settings(**METRIC_CONFIGURED)
    def test_metric_report_failure_is_recorded_in_heartbeat(self):
        """单项指标发送失败但心跳发送成功时，心跳必须反映未送达的批次。"""
        collector = make_collector()
        source = {"query_ok": 1, "receive_time": 1794556370, "age_seconds": 30}
        doris = {"query_ok": 1, "has_watermark": 1, "receive_time": 1794556310}
        with (
            mock.patch(TASK_COLLECTOR_CONFIG) as mock_model,
            mock.patch(TASK_SAMPLE_SOURCE, return_value=source),
            mock.patch(TASK_SAMPLE_STORAGE, return_value=doris),
            mock.patch(TASK_METRIC) as mock_metric,
        ):
            mock_model.objects.filter.return_value = [collector]
            # 第 1 次发送（采集项批次）失败，第 2 次发送（心跳）成功
            mock_metric.return_value.report.side_effect = [None, {"result": ["ok"]}]
            collector_log_flow_check()

            self.assertEqual(mock_metric.call_count, 2)
            heartbeat = next(r for r in reported_records(mock_metric) if "log_collect_check_heartbeat" in r["metrics"])
            self.assertEqual(heartbeat["metrics"]["log_collect_metric_report_failed"], 1)
            self.assertEqual(heartbeat["metrics"]["log_collect_collector_failed"], 0)
            self.assertEqual(heartbeat["metrics"]["log_collect_collector_skipped"], 0)

    @override_settings(**METRIC_CONFIGURED)
    def test_heartbeat_report_failure_is_logged(self):
        """心跳自身发送失败无法写回心跳，至少要有独立日志。"""
        collector = make_collector()
        source = {"query_ok": 1, "receive_time": 1794556370, "age_seconds": 30}
        doris = {"query_ok": 1, "has_watermark": 1, "receive_time": 1794556310}
        with (
            mock.patch(TASK_COLLECTOR_CONFIG) as mock_model,
            mock.patch(TASK_SAMPLE_SOURCE, return_value=source),
            mock.patch(TASK_SAMPLE_STORAGE, return_value=doris),
            mock.patch(TASK_METRIC) as mock_metric,
            mock.patch(TASK_LOGGER) as mock_logger,
        ):
            mock_model.objects.filter.return_value = [collector]
            mock_metric.return_value.report.return_value = None
            collector_log_flow_check()

            mock_logger.warning.assert_any_call("[CollectorLogFlowCheck] heartbeat report failed, batches=%s", 1)

    @override_settings(
        **METRIC_CONFIGURED,
        LOG_FLOW_METRIC_CHUNK_SIZE=500,
        LOG_FLOW_TIME_LIMIT=450,
        LOG_FLOW_REPORT_RESERVE_SECONDS=60,
    )
    def test_preserves_results_before_hard_kill_on_slow_doris(self):
        collectors = [make_collector(collector_config_id=3000 + i) for i in range(18)]
        source = {"query_ok": 1, "receive_time": 1794556370, "age_seconds": 30}
        doris = {"query_ok": 1, "has_watermark": 1, "receive_time": 1794556310}
        successful_queries = []

        def fake_sample_storage(_collector, storage_type, **_kwargs):
            if len(successful_queries) >= 17:
                # 模拟第 18 次 Doris 慢查导致 Celery 硬杀：BaseException 不会被任务捕获
                raise SystemExit("celery hard kill")
            successful_queries.append(storage_type)
            return doris

        with (
            mock.patch(TASK_COLLECTOR_CONFIG) as mock_model,
            mock.patch(TASK_SAMPLE_SOURCE, return_value=source) as mock_src,
            mock.patch(TASK_SAMPLE_STORAGE, side_effect=fake_sample_storage) as mock_st,
            mock.patch(TASK_METRIC) as mock_metric,
        ):
            mock_model.objects.filter.return_value = collectors
            with self.assertRaises(SystemExit):
                collector_log_flow_check()

            self.assertEqual(mock_src.call_count, 18)
            self.assertEqual(mock_st.call_count, 18)
            self.assertEqual(successful_queries, ["doris"] * 17)
            # 前 17 个采集项已分别上报；硬杀发生时尚未产生心跳
            self.assertEqual(mock_metric.call_count, 17)
            self.assertEqual(len(reported_records(mock_metric)), 34)

    @override_settings(**METRIC_CONFIGURED, LOG_FLOW_TIME_LIMIT=100, LOG_FLOW_REPORT_RESERVE_SECONDS=0)
    def test_soft_deadline_stops_queries_and_reports_heartbeat(self):
        collectors = [make_collector(collector_config_id=2178), make_collector(collector_config_id=2179)]
        with (
            mock.patch(TASK_COLLECTOR_CONFIG) as mock_model,
            mock.patch(TASK_SAMPLE_SOURCE) as mock_src,
            mock.patch(TASK_SAMPLE_STORAGE) as mock_st,
            mock.patch(TASK_METRIC) as mock_metric,
            mock.patch(TASK_FLOW_CLOCK, side_effect=fake_clock(0, 200, 200, 200)),
        ):
            mock_model.objects.filter.return_value = collectors
            collector_log_flow_check()

            mock_src.assert_not_called()
            mock_st.assert_not_called()
            self.assertEqual(mock_metric.call_count, 1)
            heartbeat = mock_metric.call_args.kwargs["records"][0]
            self.assertEqual(heartbeat["metrics"]["log_collect_collector_total"], 2)
            self.assertEqual(heartbeat["metrics"]["log_collect_collector_skipped"], 2)
            self.assertEqual(heartbeat["metrics"]["log_collect_check_heartbeat"], 1)

    @override_settings(**METRIC_CONFIGURED, LOG_FLOW_TIME_LIMIT=100, LOG_FLOW_REPORT_RESERVE_SECONDS=0)
    def test_soft_deadline_advances_cursor_and_next_round_covers_remaining(self):
        """软截止只处理了前 1 项时，下一轮必须从剩余项开始，最终覆盖全部采集项。"""
        collectors = [make_collector(collector_config_id=3000 + i) for i in range(3)]
        source = {"query_ok": 1, "receive_time": 1794556370, "age_seconds": 30}
        storage = {"query_ok": 1, "has_watermark": 1, "receive_time": 1794556310}

        # 第 1 轮：首项后时钟跳到 200 触发软截止；共 7 次时钟调用。
        with (
            mock.patch(TASK_COLLECTOR_CONFIG) as mock_model,
            mock.patch(TASK_SAMPLE_SOURCE, return_value=source) as mock_src,
            mock.patch(TASK_SAMPLE_STORAGE, return_value=storage),
            mock.patch(TASK_METRIC) as mock_metric,
            mock.patch(TASK_FLOW_CLOCK, side_effect=fake_clock(0, 0, 0, 0, 200, 200, 200)) as mock_clock1,
        ):
            mock_model.objects.filter.return_value = collectors
            collector_log_flow_check()

            self.assertEqual(mock_clock1.call_count, 7)
            self.assertEqual(mock_src.call_count, 1)
            self.assertEqual(mock_src.call_args_list[0].args[0].collector_config_id, 3000)
            heartbeat = next(r for r in reported_records(mock_metric) if "log_collect_check_heartbeat" in r["metrics"])
            self.assertEqual(heartbeat["metrics"]["log_collect_check_cursor"], 1)
            self.assertEqual(heartbeat["metrics"]["log_collect_collector_skipped"], 2)
        self.assertEqual(self.flow_cache.get(LOG_FLOW_CURSOR_CACHE_KEY), 1)

        # 第 2 轮：从游标 1 起整轮跑完；共 12 次时钟调用。
        with (
            mock.patch(TASK_COLLECTOR_CONFIG) as mock_model,
            mock.patch(TASK_SAMPLE_SOURCE, return_value=source) as mock_src,
            mock.patch(TASK_SAMPLE_STORAGE, return_value=storage),
            mock.patch(TASK_METRIC) as mock_metric,
            mock.patch(TASK_FLOW_CLOCK, side_effect=fake_clock(0)) as mock_clock2,
        ):
            mock_model.objects.filter.return_value = collectors
            collector_log_flow_check()

            self.assertEqual(mock_clock2.call_count, 12)
            covered = {call.args[0].collector_config_id for call in mock_src.call_args_list}
            self.assertEqual(covered, {3000, 3001, 3002})
            heartbeat = next(r for r in reported_records(mock_metric) if "log_collect_check_heartbeat" in r["metrics"])
            self.assertEqual(heartbeat["metrics"]["log_collect_check_cursor"], 0)
            self.assertEqual(heartbeat["metrics"]["log_collect_collector_skipped"], 0)
        self.assertEqual(self.flow_cache.get(LOG_FLOW_CURSOR_CACHE_KEY), 0)

    @override_settings(**METRIC_CONFIGURED)
    def test_hard_kill_mid_round_leaves_cursor_at_remaining_collectors(self):
        """硬杀时游标已占住当前项，下一轮从后续项继续。"""
        collectors = [make_collector(collector_config_id=3000 + i) for i in range(3)]
        source = {"query_ok": 1, "receive_time": 1794556370, "age_seconds": 30}
        storage = {"query_ok": 1, "has_watermark": 1, "receive_time": 1794556310}

        def fake_sample_storage(collector, _storage_type, **_kwargs):
            if collector.collector_config_id == 3001:
                raise SystemExit("celery hard kill")
            return storage

        with (
            mock.patch(TASK_COLLECTOR_CONFIG) as mock_model,
            mock.patch(TASK_SAMPLE_SOURCE, return_value=source) as mock_src,
            mock.patch(TASK_SAMPLE_STORAGE, side_effect=fake_sample_storage),
            mock.patch(TASK_METRIC) as mock_metric,
        ):
            mock_model.objects.filter.return_value = collectors
            with self.assertRaises(SystemExit):
                collector_log_flow_check()

            self.assertEqual(mock_src.call_count, 2)
            # 首项结果在硬杀前已经上报
            self.assertEqual(len(reported_records(mock_metric)), 2)
        # 游标 2：下一轮从 3002 起，不再卡在 3001。
        self.assertEqual(self.flow_cache.get(LOG_FLOW_CURSOR_CACHE_KEY), 2)

        with (
            mock.patch(TASK_COLLECTOR_CONFIG) as mock_model,
            mock.patch(TASK_SAMPLE_SOURCE, return_value=source) as mock_src2,
            mock.patch(TASK_SAMPLE_STORAGE, return_value=storage),
            mock.patch(TASK_METRIC),
        ):
            mock_model.objects.filter.return_value = collectors
            collector_log_flow_check()

            self.assertEqual(mock_src2.call_args_list[0].args[0].collector_config_id, 3002)
            self.assertEqual(
                {call.args[0].collector_config_id for call in mock_src2.call_args_list}, {3000, 3001, 3002}
            )

    @override_settings(
        **METRIC_CONFIGURED,
        LOG_FLOW_TIME_LIMIT=1,
        LOG_FLOW_REPORT_RESERVE_SECONDS=0,
        LOG_FLOW_HEARTBEAT_RESERVE_SECONDS=0.25,
        LOG_FLOW_SOURCE_QUERY_TIMEOUT=60,
        LOG_FLOW_STORAGE_QUERY_TIMEOUT=25,
    )
    def test_first_item_timeout_keeps_next_collector_sampled(self):
        """1s 时限 + 2s tail 替身：首项超时后下一项、Doris 与心跳仍执行。"""
        now = [0.0]

        def clock():
            return now[0]

        def tail_stub(*, collector_config_id, request_timeout=None, **_kwargs):
            # 拿不到预算的 2s tail 会越过 1s 时限，用 SystemExit 模拟硬杀。
            if request_timeout is None or request_timeout >= 2:
                raise SystemExit("celery hard kill: tail 2s > time_limit 1s")
            if collector_config_id == 3000:
                now[0] += 0.2
                raise ReadTimeout("bk-log tail budget exceeded")
            return [{"origin": {"time": 1794556370}}]

        collectors = [make_collector(collector_config_id=3000), make_collector(collector_config_id=3001)]
        storage = {"query_ok": 1, "has_watermark": 1, "receive_time": 1794556310}
        with (
            mock.patch(TASK_COLLECTOR_CONFIG) as mock_model,
            mock.patch(f"{API_BK_LOG}.get_collector_tail_log.request", side_effect=tail_stub) as mock_tail,
            mock.patch(TASK_SAMPLE_STORAGE, return_value=storage) as mock_st,
            mock.patch(TASK_METRIC) as mock_metric,
            mock.patch(TASK_FLOW_CLOCK, side_effect=clock),
        ):
            mock_model.objects.filter.return_value = collectors
            collector_log_flow_check()

            # tail 与 Doris 预算都被裁剪到剩余时间
            budgets = [call.kwargs["request_timeout"] for call in mock_tail.call_args_list]
            self.assertEqual(len(budgets), 2)
            self.assertTrue(all(0 < budget < 2 for budget in budgets), budgets)
            self.assertEqual(mock_st.call_count, 2)
            self.assertTrue(all(0 < call.kwargs["timeout"] <= 0.75 for call in mock_st.call_args_list))

            built = reported_records(mock_metric)
            source_records = [r for r in built if "log_collect_source_query_ok" in r["metrics"]]
            self.assertEqual([r["metrics"]["log_collect_source_query_ok"] for r in source_records], [0, 1])
            heartbeat = next(r for r in built if "log_collect_check_heartbeat" in r["metrics"])
            self.assertEqual(heartbeat["metrics"]["log_collect_check_heartbeat"], 1)
            self.assertEqual(heartbeat["metrics"]["log_collect_collector_skipped"], 0)
            # 3 次上报预算均为心跳窗口 0.25s
            self.assertEqual(mock_metric.call_count, 3)
            report_budgets = [call.kwargs["request_timeout"] for call in mock_metric.return_value.report.call_args_list]
            self.assertEqual(report_budgets, [0.25, 0.25, 0.25])
        self.assertEqual(self.flow_cache.get(LOG_FLOW_CURSOR_CACHE_KEY), 0)

    @override_settings(**METRIC_CONFIGURED, LOG_FLOW_SOURCE_QUERY_TIMEOUT=0)
    def test_zero_source_timeout_still_samples(self):
        """tail 预算误配为 0 时不能整轮空转。"""
        collector = make_collector()
        source = {"query_ok": 1, "receive_time": 1794556370, "age_seconds": 30}
        storage = {"query_ok": 1, "has_watermark": 1, "receive_time": 1794556310}
        with (
            mock.patch(TASK_COLLECTOR_CONFIG) as mock_model,
            mock.patch(TASK_SAMPLE_SOURCE, return_value=source) as mock_src,
            mock.patch(TASK_SAMPLE_STORAGE, return_value=storage),
            mock.patch(TASK_METRIC) as mock_metric,
        ):
            mock_model.objects.filter.return_value = [collector]
            collector_log_flow_check()
            self.assertEqual(mock_src.call_count, 1)
            heartbeat = next(r for r in reported_records(mock_metric) if "log_collect_check_heartbeat" in r["metrics"])
            self.assertEqual(heartbeat["metrics"]["log_collect_collector_skipped"], 0)

    @override_settings(**METRIC_CONFIGURED, LOG_FLOW_METRIC_CHUNK_SIZE=0)
    def test_zero_chunk_size_does_not_break_round(self):
        """配置项误设为 0 时不应让 range() 抛 ValueError 拖垮整轮。"""
        collector = make_collector()
        source = {"query_ok": 1, "receive_time": 1794556370, "age_seconds": 30}
        storage = {"query_ok": 1, "has_watermark": 1, "receive_time": 1794556310}
        with (
            mock.patch(TASK_COLLECTOR_CONFIG) as mock_model,
            mock.patch(TASK_SAMPLE_SOURCE, return_value=source),
            mock.patch(TASK_SAMPLE_STORAGE, return_value=storage),
            mock.patch(TASK_METRIC) as mock_metric,
        ):
            mock_model.objects.filter.return_value = [collector]
            collector_log_flow_check()
            built = reported_records(mock_metric)
            self.assertEqual(len(built), 3)
            self.assertTrue(any("log_collect_check_heartbeat" in r["metrics"] for r in built))

    @override_settings(**METRIC_CONFIGURED, LOG_FLOW_TIME_LIMIT=100, LOG_FLOW_REPORT_RESERVE_SECONDS=9999)
    def test_reserve_over_budget_still_samples(self):
        """预留误配大于预算时不能把软截止压到 0，否则每轮 0 项、游标永不推进。"""
        collector = make_collector()
        source = {"query_ok": 1, "receive_time": 1794556370, "age_seconds": 30}
        storage = {"query_ok": 1, "has_watermark": 1, "receive_time": 1794556310}
        with (
            mock.patch(TASK_COLLECTOR_CONFIG) as mock_model,
            mock.patch(TASK_SAMPLE_SOURCE, return_value=source) as mock_src,
            mock.patch(TASK_SAMPLE_STORAGE, return_value=storage),
            mock.patch(TASK_METRIC) as mock_metric,
            mock.patch(TASK_FLOW_CLOCK, side_effect=fake_clock(0, 0, 0, 0)),
        ):
            mock_model.objects.filter.return_value = [collector]
            collector_log_flow_check()

            self.assertEqual(mock_src.call_count, 1)
            heartbeat = next(r for r in reported_records(mock_metric) if "log_collect_check_heartbeat" in r["metrics"])
            self.assertEqual(heartbeat["metrics"]["log_collect_collector_skipped"], 0)

    @override_settings(
        **METRIC_CONFIGURED,
        LOG_FLOW_METRIC_CHUNK_SIZE=1,
        LOG_FLOW_TIME_LIMIT=2,
        LOG_FLOW_REPORT_RESERVE_SECONDS=0.9,
        LOG_FLOW_HEARTBEAT_RESERVE_SECONDS=0.5,
        LOG_FLOW_SOURCE_QUERY_TIMEOUT=60,
        LOG_FLOW_STORAGE_QUERY_TIMEOUT=25,
    )
    def test_chunk_budget_is_recomputed_before_each_batch(self):
        """首批耗时后，第二批必须按绝对截止时间拿到更小的预算，且心跳仍能发送。"""
        collector = make_collector()
        source = {"query_ok": 1, "receive_time": 1794556370, "age_seconds": 30}
        storage = {"query_ok": 1, "has_watermark": 1, "receive_time": 1794556310}
        now = [0.0]

        def clock():
            return now[0]

        def fake_sample_source(_collector, **_kwargs):
            now[0] = 0.6
            return source

        def report(request_timeout=None):
            timeout = round(request_timeout or 0.0, 1)
            if timeout == 0.9:
                now[0] += 0.6
                return {"result": ["ok"]}
            if timeout == 0.3:
                now[0] += 0.3
                return None
            return {"result": ["ok"]}

        with (
            mock.patch(TASK_COLLECTOR_CONFIG) as mock_model,
            mock.patch(TASK_SAMPLE_SOURCE, side_effect=fake_sample_source),
            mock.patch(TASK_SAMPLE_STORAGE, return_value=storage),
            mock.patch(TASK_METRIC) as mock_metric,
            mock.patch(TASK_FLOW_CLOCK, side_effect=clock),
        ):
            mock_model.objects.filter.return_value = [collector]
            mock_metric.return_value.report.side_effect = report
            collector_log_flow_check()

            budgets = [call.kwargs["request_timeout"] for call in mock_metric.return_value.report.call_args_list]
            self.assertEqual(mock_metric.call_count, 3)
            self.assertEqual(len(budgets), 3)
            self.assertAlmostEqual(budgets[0], 0.9)
            self.assertAlmostEqual(budgets[1], 0.3)
            self.assertAlmostEqual(budgets[2], 0.5)
            self.assertLess(budgets[1], budgets[0])
            self.assertAlmostEqual(now[0], 1.5)
            self.assertLess(now[0], 2.0)
            heartbeat = next(r for r in reported_records(mock_metric) if "log_collect_check_heartbeat" in r["metrics"])
            self.assertEqual(heartbeat["metrics"]["log_collect_metric_report_failed"], 1)
            self.assertEqual(heartbeat["metrics"]["log_collect_collector_skipped"], 0)

    @override_settings(
        **METRIC_CONFIGURED,
        LOG_FLOW_METRIC_CHUNK_SIZE=1,
        LOG_FLOW_TIME_LIMIT=2,
        LOG_FLOW_REPORT_RESERVE_SECONDS=0.9,
        LOG_FLOW_HEARTBEAT_RESERVE_SECONDS=0.5,
        LOG_FLOW_SOURCE_QUERY_TIMEOUT=60,
        LOG_FLOW_STORAGE_QUERY_TIMEOUT=25,
    )
    def test_exhausted_budget_counts_report_failure_and_rewinds_cursor(self):
        """预算耗尽时回退游标并保留心跳。"""
        collector = make_collector()
        source = {"query_ok": 1, "receive_time": 1794556370, "age_seconds": 30}
        storage = {"query_ok": 1, "has_watermark": 1, "receive_time": 1794556310}
        now = [0.0]

        def clock():
            return now[0]

        def fake_sample_source(_collector, **_kwargs):
            now[0] = 0.6
            return source

        def report(request_timeout=None):
            if round(request_timeout or 0.0, 1) == 0.9:
                now[0] += 0.9
            return {"result": ["ok"]}

        with (
            mock.patch(TASK_COLLECTOR_CONFIG) as mock_model,
            mock.patch(TASK_SAMPLE_SOURCE, side_effect=fake_sample_source),
            mock.patch(TASK_SAMPLE_STORAGE, return_value=storage),
            mock.patch(TASK_METRIC) as mock_metric,
            mock.patch(TASK_LOGGER) as mock_logger,
            mock.patch(TASK_FLOW_CLOCK, side_effect=clock),
        ):
            mock_model.objects.filter.return_value = [collector]
            mock_metric.return_value.report.side_effect = report
            collector_log_flow_check()

            budgets = [call.kwargs["request_timeout"] for call in mock_metric.return_value.report.call_args_list]
            self.assertEqual(mock_metric.call_count, 2)
            self.assertEqual(len(budgets), 2)
            self.assertAlmostEqual(budgets[0], 0.9)
            self.assertAlmostEqual(budgets[1], 0.5)
            self.assertAlmostEqual(now[0], 1.5)
            self.assertLess(now[0], 2.0)
            mock_logger.warning.assert_any_call(
                "[CollectorLogFlowCheck] metric report skipped, reason=budget exhausted, batches=%s", 1
            )
            heartbeat = next(r for r in reported_records(mock_metric) if "log_collect_check_heartbeat" in r["metrics"])
            self.assertEqual(heartbeat["metrics"]["log_collect_metric_report_failed"], 1)
            self.assertEqual(heartbeat["metrics"]["log_collect_collector_failed"], 0)
            self.assertEqual(heartbeat["metrics"]["log_collect_collector_skipped"], 1)
        self.assertEqual(self.flow_cache.get(LOG_FLOW_CURSOR_CACHE_KEY), 0)

    @override_settings(
        **METRIC_CONFIGURED,
        LOG_FLOW_METRIC_CHUNK_SIZE=1,
        LOG_FLOW_TIME_LIMIT=2,
        LOG_FLOW_REPORT_RESERVE_SECONDS=0.9,
        LOG_FLOW_HEARTBEAT_RESERVE_SECONDS=0.5,
        LOG_FLOW_SOURCE_QUERY_TIMEOUT=60,
        LOG_FLOW_STORAGE_QUERY_TIMEOUT=25,
    )
    def test_exhausted_budget_does_not_skip_middle_collector_next_round(self):
        """中途耗尽时游标回退到未完成项。"""
        collectors = [make_collector(collector_config_id=3000 + i) for i in range(3)]
        source = {"query_ok": 1, "receive_time": 1794556370, "age_seconds": 30}
        storage = {"query_ok": 1, "has_watermark": 1, "receive_time": 1794556310}
        now = [0.0]

        def clock():
            return now[0]

        def fake_sample_source(_collector, **_kwargs):
            now[0] = 0.6
            return source

        def report(request_timeout=None):
            if round(request_timeout or 0.0, 1) == 0.9:
                now[0] += 0.9
            return {"result": ["ok"]}

        with (
            mock.patch(TASK_COLLECTOR_CONFIG) as mock_model,
            mock.patch(TASK_SAMPLE_SOURCE, side_effect=fake_sample_source) as mock_src,
            mock.patch(TASK_SAMPLE_STORAGE, return_value=storage),
            mock.patch(TASK_METRIC) as mock_metric,
            mock.patch(TASK_FLOW_CLOCK, side_effect=clock),
        ):
            mock_model.objects.filter.return_value = collectors
            mock_metric.return_value.report.side_effect = report
            collector_log_flow_check()

            self.assertEqual(mock_src.call_count, 1)
            heartbeat = next(r for r in reported_records(mock_metric) if "log_collect_check_heartbeat" in r["metrics"])
            self.assertEqual(heartbeat["metrics"]["log_collect_collector_total"], 3)
            self.assertEqual(heartbeat["metrics"]["log_collect_collector_failed"], 0)
            self.assertEqual(heartbeat["metrics"]["log_collect_collector_skipped"], 3)
            self.assertEqual(heartbeat["metrics"]["log_collect_metric_report_failed"], 1)
        # 耗尽后回退到 0。
        self.assertEqual(self.flow_cache.get(LOG_FLOW_CURSOR_CACHE_KEY), 0)

    @override_settings(
        **METRIC_CONFIGURED,
        LOG_FLOW_METRIC_CHUNK_SIZE=1,
        LOG_FLOW_TIME_LIMIT=2,
        LOG_FLOW_REPORT_RESERVE_SECONDS=0.9,
        LOG_FLOW_HEARTBEAT_RESERVE_SECONDS=0.5,
        LOG_FLOW_SOURCE_QUERY_TIMEOUT=60,
        LOG_FLOW_STORAGE_QUERY_TIMEOUT=25,
    )
    def test_heartbeat_reports_rewound_cursor_after_mid_round_exhaustion(self):
        """非零起始游标 + 中途耗尽时，心跳与缓存都必须是回退后的起点。"""
        collectors = [make_collector(collector_config_id=3000 + i) for i in range(3)]
        self.flow_cache.set(LOG_FLOW_CURSOR_CACHE_KEY, 1)
        source = {"query_ok": 1, "receive_time": 1794556370, "age_seconds": 30}
        storage = {"query_ok": 1, "has_watermark": 1, "receive_time": 1794556310}
        # 第 8 次时钟（第 2 个采集项的首批上报）越过 item_deadline，触发预算耗尽。
        clock = fake_clock(*([0.0] * 7 + [1.5] * 5))

        with (
            mock.patch(TASK_COLLECTOR_CONFIG) as mock_model,
            mock.patch(TASK_SAMPLE_SOURCE, return_value=source),
            mock.patch(TASK_SAMPLE_STORAGE, return_value=storage),
            mock.patch(TASK_METRIC) as mock_metric,
            mock.patch(TASK_FLOW_CLOCK, side_effect=clock),
        ):
            mock_model.objects.filter.return_value = collectors
            mock_metric.return_value.report.return_value = {"result": ["ok"]}
            collector_log_flow_check()

            heartbeat = next(r for r in reported_records(mock_metric) if "log_collect_check_heartbeat" in r["metrics"])
            self.assertEqual(heartbeat["metrics"]["log_collect_check_cursor"], 2)
            self.assertEqual(heartbeat["metrics"]["log_collect_metric_report_failed"], 2)
        self.assertEqual(self.flow_cache.get(LOG_FLOW_CURSOR_CACHE_KEY), 2)

    @override_settings(
        **METRIC_CONFIGURED,
        LOG_FLOW_METRIC_CHUNK_SIZE=1,
        LOG_FLOW_TIME_LIMIT=2,
        LOG_FLOW_REPORT_RESERVE_SECONDS=0.9,
        LOG_FLOW_HEARTBEAT_RESERVE_SECONDS=0.5,
        LOG_FLOW_SOURCE_QUERY_TIMEOUT=60,
        LOG_FLOW_STORAGE_QUERY_TIMEOUT=25,
    )
    def test_cursor_rewind_failure_is_logged(self):
        """回退写入失败时明确告警，心跳保留上一次成功的游标值。"""
        collectors = [make_collector(collector_config_id=3000 + i) for i in range(3)]
        source = {"query_ok": 1, "receive_time": 1794556370, "age_seconds": 30}
        storage = {"query_ok": 1, "has_watermark": 1, "receive_time": 1794556310}
        now = [0.0]
        real_set = tasks_module.cache.set
        writes = [0]

        def flaky_set(*args, **kwargs):
            writes[0] += 1
            if writes[0] > 1:
                raise RuntimeError("cache down")
            return real_set(*args, **kwargs)

        def clock():
            return now[0]

        def fake_sample_source(_collector, **_kwargs):
            now[0] = 0.6
            return source

        def report(request_timeout=None):
            if round(request_timeout or 0.0, 1) == 0.9:
                now[0] += 0.9
            return {"result": ["ok"]}

        with (
            mock.patch(TASK_COLLECTOR_CONFIG) as mock_model,
            mock.patch(TASK_SAMPLE_SOURCE, side_effect=fake_sample_source),
            mock.patch(TASK_SAMPLE_STORAGE, return_value=storage),
            mock.patch(TASK_METRIC) as mock_metric,
            mock.patch(TASK_LOGGER) as mock_logger,
            mock.patch(TASK_FLOW_CLOCK, side_effect=clock),
            mock.patch.object(tasks_module.cache, "set", side_effect=flaky_set),
        ):
            mock_model.objects.filter.return_value = collectors
            mock_metric.return_value.report.side_effect = report
            collector_log_flow_check()

            mock_logger.warning.assert_any_call(
                "[CollectorLogFlowCheck] cursor rewind failed, next round may skip collector"
            )
            heartbeat = next(r for r in reported_records(mock_metric) if "log_collect_check_heartbeat" in r["metrics"])
            self.assertEqual(heartbeat["metrics"]["log_collect_check_cursor"], 1)
        self.assertEqual(self.flow_cache.get(LOG_FLOW_CURSOR_CACHE_KEY), 1)

    @override_settings(
        **METRIC_CONFIGURED,
        LOG_FLOW_PERIOD_MINUTES=60,
        LOG_FLOW_TIME_LIMIT=2700,
        LOG_FLOW_REPORT_RESERVE_SECONDS=337,
        LOG_FLOW_HEARTBEAT_RESERVE_SECONDS=84,
        LOG_FLOW_METRIC_CHUNK_SIZE=500,
        LOG_FLOW_SOURCE_QUERY_TIMEOUT=60,
        LOG_FLOW_STORAGE_QUERY_TIMEOUT=25,
    )
    def test_long_period_reserve_is_clamped_to_report_serializer_range(self):
        """合法长周期配置推导出的 337s 必须在下发前裁剪到序列化器上限。"""
        collector = make_collector()
        source = {"query_ok": 1, "receive_time": 1794556370, "age_seconds": 30}
        storage = {"query_ok": 1, "has_watermark": 1, "receive_time": 1794556310}
        with (
            mock.patch(TASK_COLLECTOR_CONFIG) as mock_model,
            mock.patch(TASK_SAMPLE_SOURCE, return_value=source),
            mock.patch(TASK_SAMPLE_STORAGE, return_value=storage),
            mock.patch(TASK_METRIC) as mock_metric,
            mock.patch(TASK_FLOW_CLOCK, side_effect=fake_clock(0, 0, 0, 0)),
        ):
            mock_model.objects.filter.return_value = [collector]
            mock_metric.return_value.report.return_value = {"result": ["ok"]}
            collector_log_flow_check()

            budgets = [call.kwargs["request_timeout"] for call in mock_metric.return_value.report.call_args_list]
            self.assertEqual(mock_metric.call_count, 2)
            self.assertEqual(len(budgets), 2)
            self.assertEqual(budgets[0], REPORT_REQUEST_TIMEOUT_MAX)
            self.assertAlmostEqual(budgets[1], 84.0)
            serializer = ReportMetricSerializer(
                data={"data_id": 1, "access_token": "token", "data": [], "request_timeout": budgets[0]}
            )
            self.assertTrue(serializer.is_valid(), serializer.errors)
            heartbeat = next(r for r in reported_records(mock_metric) if "log_collect_check_heartbeat" in r["metrics"])
            self.assertEqual(heartbeat["metrics"]["log_collect_metric_report_failed"], 0)

    @override_settings(**METRIC_CONFIGURED)
    def test_collectors_sorted_by_config_id_before_rotation(self):
        """新采集项 ID 更大，升序后排队尾，避免位置游标因列表头部插入而整体错位。"""
        collectors = [
            make_collector(collector_config_id=3002),
            make_collector(collector_config_id=3000),
            make_collector(collector_config_id=3001),
        ]
        source = {"query_ok": 1, "receive_time": 1794556370, "age_seconds": 30}
        storage = {"query_ok": 1, "has_watermark": 1, "receive_time": 1794556310}
        with (
            mock.patch(TASK_COLLECTOR_CONFIG) as mock_model,
            mock.patch(TASK_SAMPLE_SOURCE, return_value=source) as mock_src,
            mock.patch(TASK_SAMPLE_STORAGE, return_value=storage),
            mock.patch(TASK_METRIC),
        ):
            mock_model.objects.filter.return_value = collectors
            collector_log_flow_check()

            order = [call.args[0].collector_config_id for call in mock_src.call_args_list]
            self.assertEqual(order, [3000, 3001, 3002])


class FlowCursorHelpersTests(FlowCacheIsolationMixin, TestCase):
    def test_zero_total_has_no_cursor(self):
        self.assertEqual(_get_flow_cursor(0), 0)
        _set_flow_cursor(0, 0, 1)
        self.assertIsNone(self.flow_cache.get(LOG_FLOW_CURSOR_CACHE_KEY))

    def test_out_of_range_cursor_is_normalized(self):
        self.flow_cache.set(LOG_FLOW_CURSOR_CACHE_KEY, 7, 60)
        self.assertEqual(_get_flow_cursor(3), 1)

    def test_invalid_cursor_falls_back_to_zero(self):
        self.flow_cache.set(LOG_FLOW_CURSOR_CACHE_KEY, "bad", 60)
        self.assertEqual(_get_flow_cursor(3), 0)

    def test_rotate_and_full_round_reset(self):
        collectors = ["a", "b", "c"]
        self.assertEqual(_rotate_collectors(collectors, 0), collectors)
        self.assertEqual(_rotate_collectors(collectors, 1), ["b", "c", "a"])
        _set_flow_cursor(3, 1, 3)
        self.assertEqual(self.flow_cache.get(LOG_FLOW_CURSOR_CACHE_KEY), 0)


class FlowRequestTimeoutTests(TestCase):
    """预算必须落到 HTTP 层。"""

    @override_settings(**METRIC_CONFIGURED, LOG_FLOW_METRIC_CHUNK_SIZE=BKMONITOR_METRIC_MAX_BATCH_SIZE + 100)
    def test_chunk_size_is_capped_at_report_batch_limit(self):
        """单批不超过 ReportMetric 上限。"""
        records = [
            {"target": "t", "metrics": {"log_collect_check_heartbeat": 1}, "dimension": {}}
            for _ in range(BKMONITOR_METRIC_MAX_BATCH_SIZE + 100)
        ]
        with (
            mock.patch(TASK_FLOW_CLOCK, return_value=0.0),
            mock.patch(TASK_METRIC) as mock_metric,
        ):
            mock_metric.return_value.report.return_value = {"result": ["ok"]}
            failed, exhausted = _report_flow_metrics(records, deadline=1000.0, cap=10.0)

        sizes = [len(call.kwargs["records"]) for call in mock_metric.call_args_list]
        self.assertEqual(sizes, [BKMONITOR_METRIC_MAX_BATCH_SIZE, 100])
        self.assertEqual(failed, 0)
        self.assertFalse(exhausted)

    def test_tail_serializer_accepts_budget(self):
        serializer = CollectorRequestSerializer(data={"collector_config_id": 2178, "request_timeout": 0.5})
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(serializer.validated_data["request_timeout"], 0.5)

    def test_tail_before_request_applies_budget_without_forwarding_it(self):
        kwargs = {"params": {"collector_config_id": 2178, "request_timeout": 0.5}, "timeout": 60}
        result = GetCollectorTailLog().before_request(kwargs)
        self.assertNotIn("request_timeout", result["params"])
        self.assertEqual(result["timeout"].total, 0.5)

    def test_report_serializer_accepts_budget(self):
        serializer = ReportMetricSerializer(
            data={"data_id": 1, "access_token": "token", "data": [], "request_timeout": 0.25}
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(serializer.validated_data["request_timeout"], 0.25)

    def test_report_before_request_applies_budget_without_forwarding_it(self):
        kwargs = {
            "json": {"data_id": 1, "access_token": "token", "data": [], "request_timeout": 0.25},
            "timeout": 60,
        }
        result = ReportMetric().before_request(kwargs)
        self.assertNotIn("request_timeout", result["json"])
        self.assertEqual(result["timeout"].total, 0.25)

    def test_report_serializer_rejects_timeout_above_max(self):
        serializer = ReportMetricSerializer(
            data={
                "data_id": 1,
                "access_token": "token",
                "data": [],
                "request_timeout": REPORT_REQUEST_TIMEOUT_MAX + 1,
            }
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("request_timeout", serializer.errors)

    def test_flow_report_timeout_clamps_to_serializer_range(self):
        self.assertEqual(_flow_report_timeout(0.0, 2616.0, 337.0), REPORT_REQUEST_TIMEOUT_MAX)
        self.assertEqual(_flow_report_timeout(0.0, 2616.0, 0.0005), REPORT_REQUEST_TIMEOUT_MIN)
        self.assertEqual(_flow_report_timeout(2616.0, 2616.0, 337.0), 0.0)
        self.assertEqual(
            _flow_report_timeout(2616.0, 2616.0, 337.0, REPORT_REQUEST_TIMEOUT_MIN),
            REPORT_REQUEST_TIMEOUT_MIN,
        )


class TailResponseSerializerTests(TestCase):
    def test_origin_time_is_kept_and_event_time_fields_are_dropped(self):
        """真实响应序列化链路必须保留上报时间，且不把正文事件时间带进采样。"""
        serializer = GetCollectorTailLogResponseSerializer(
            data={
                "origin": {"time": 1794556274, "datetime": "2026-11-13 15:51:14"},
                "start_time": 1794556000,
                "dtEventTimeStamp": 1794556000,
            }
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(serializer.validated_data["origin"]["time"], 1794556274)
        self.assertNotIn("start_time", serializer.validated_data)
        self.assertNotIn("dtEventTimeStamp", serializer.validated_data)
