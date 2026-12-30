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
import json
import uuid
from types import SimpleNamespace
from unittest import mock

from bk_resource import api
from bk_resource.utils import thread_backend
from django.conf import settings
from django.core.cache.backends.locmem import LocMemCache
from django.test import TestCase, override_settings
from django.utils import timezone
from requests.exceptions import ReadTimeout

from api.bk_base.default import GetRawdataTail
from api.bk_base_v4.default import READ_DEADLINE, DataIdTail
from api.bk_log.default import GetApiPushTailLog, GetCollectorTailLog
from api.bk_log.serializers import (
    CollectorRequestSerializer,
    GetCollectorTailLogResponseSerializer,
)
from api.bk_monitor.constants import BKMONITOR_METRIC_MAX_BATCH_SIZE
from apps.meta.constants import ConfigLevelChoices
from apps.meta.models import GlobalMetaConfig
from core import lock as lock_module
from services.web.bkbase.constants import BKBaseVersion
from services.web.databus.collector.check import log_flow_scope
from services.web.databus.collector.check.log_flow_sampler import (
    STORAGE_TYPES,
    _read_raw_path,
    _to_local_time_seconds,
    _to_seconds,
    build_storage_sample,
    build_storage_window_params,
    detect_watermark_type,
    resolve_watermark_type,
    sample_source,
    sample_storage_watermarks,
)
from services.web.databus.collector.check.log_flow_scope import (
    LOG_FLOW_MODE_CONTRACT_KEY,
    TRACE_CUSTOM_TYPE,
    WATERMARK_EVENT_TIME,
    WATERMARK_PROCESS_TIME,
    WATERMARK_RECEIVE_TIME,
    WATERMARK_TYPES,
    confirm_watermark_types,
)
from services.web.databus.tasks import (
    FLOW_SAMPLE_WORKERS,
    _build_flow_dimension,
    _build_flow_storage_records,
    _report_flow_records,
    _sample_flow_collector,
    collector_log_flow_check,
)
from services.web.query.serializers import CollectorSearchAllReqSerializer
from services.web.query.utils.doris import DorisWatermarkSQLBuilder

API_BK_LOG = "services.web.databus.collector.check.log_flow_sampler.api.bk_log"
REQUEST_LOG_HANDLER = "bk_resource.base.bk_resource_settings.REQUEST_LOG_HANDLER"
SAMPLER_LOGGER = "services.web.databus.collector.check.log_flow_sampler.logger"
SAMPLER_NOW_SECONDS = "services.web.databus.collector.check.log_flow_sampler._now_seconds"
SAMPLER_QUERY_SYNC = "services.web.databus.collector.check.log_flow_sampler.bkbase_query.query_sync"
SAMPLER_RESULT_TABLE_ID = "services.web.databus.collector.check.log_flow_sampler._result_table_id"
SAMPLER_BUILD_SQL = "services.web.query.utils.doris.DorisWatermarkSQLBuilder.build_watermark_sql"
SAMPLER_MONOTONIC = "services.web.databus.collector.check.log_flow_sampler.time.monotonic"
TASK_COLLECTOR_CONFIG = "services.web.databus.tasks.CollectorConfig"
TASK_LOGGER = "services.web.databus.tasks.logger"
TASK_METRIC = "services.web.databus.tasks.Metric"
TASK_SAMPLE_SOURCE = "services.web.databus.tasks.sample_source"
TASK_STORAGE_WATERMARKS = "services.web.databus.tasks.sample_storage_watermarks"
TASK_BUILD_STORAGE_SAMPLE = "services.web.databus.tasks.build_storage_sample"
TASK_THREAD_POOL = "services.web.databus.tasks.ThreadPool"
TASK_CLASSIFY_COLLECTOR = "services.web.databus.tasks.classify_collector"
TASK_LOAD_MODE_CONTRACTS = "services.web.databus.tasks.load_mode_contracts"
TASK_COLLECTOR_PLUGIN = "services.web.databus.tasks.CollectorPlugin"

METRIC_CONFIGURED = {
    "LOG_EXPORT_STATUS_DATA_ID": 1,
    "LOG_EXPORT_STATUS_ACCESS_TOKEN": "token",
}
METRIC_UNCONFIGURED = {
    "LOG_EXPORT_STATUS_DATA_ID": 0,
    "LOG_EXPORT_STATUS_ACCESS_TOKEN": "",
}
SOURCE_OK = {
    "watermark_type": WATERMARK_RECEIVE_TIME,
    "executed": 1,
    "query_ok": 1,
    "has_data": 1,
    "watermark": 1794556370,
    "age_seconds": 30,
}
SOURCE_FAILED = {
    "watermark_type": WATERMARK_RECEIVE_TIME,
    "executed": 1,
    "query_ok": 0,
    "has_data": None,
    "watermark": None,
    "age_seconds": None,
}
DORIS_SAMPLE_OK = {
    "watermark_type": WATERMARK_RECEIVE_TIME,
    "executed": 1,
    "query_ok": 1,
    "has_data": 1,
    "watermark": 1794556310,
    "age_seconds": 90,
}
MODE_CONTRACT = {"watermark_type": WATERMARK_RECEIVE_TIME}


def make_scope(watermark_type=WATERMARK_RECEIVE_TIME, clean_status="ready"):
    """只读投影桩。"""
    return {
        "source_platform": "bk_log",
        "custom_type": "log",
        "clean_status": clean_status,
        "watermark_type": watermark_type,
        "created_at": 1700000000,
        "start_time_source_path": None,
        "storage_result_table_id": None,
    }


def storage_snapshot(collectors, query_ok=1, watermark_type=WATERMARK_RECEIVE_TIME):
    """整轮快照桩。"""
    ids = {c.collector_config_id for c in collectors}
    return {
        "watermark_type": watermark_type,
        "query_ok": query_ok,
        "watermarks": {i: 1794556310 for i in ids} if query_ok else {},
        "present_ids": ids if query_ok else set(),
        "failed_ids": set() if query_ok else ids,
        "executed_ids": ids,
        "duration_seconds": 1.2,
        "executed": int(bool(ids)),
        "mode_query_ok": query_ok if ids else None,
    }


def mode_snapshots(collectors, query_ok=1):
    """三模式快照桩。"""
    return {mode: storage_snapshot(collectors, query_ok=query_ok, watermark_type=mode) for mode in WATERMARK_TYPES}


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
    """构造一个轻量采集项桩，仅暴露采样/维度用到的属性。"""
    return SimpleNamespace(
        collector_config_id=collector_config_id,
        collector_plugin_id=collector_plugin_id,
        system_id=system_id,
        bk_data_id=bk_data_id,
        custom_type=custom_type,
        source_platform=source_platform,
        bkbase_v4_resources={},
        bkbase_table_id=None,
        processing_id=None,
    )


def reported_records(mock_metric):
    """汇总分批上报调用中的 records。"""
    records = []
    for call in mock_metric.call_args_list:
        records.extend(call.kwargs.get("records", []))
    return records


def sync_pool(processes):
    """同步执行的线程池桩，避免 Django TestCase 事务对工作线程不可见。"""

    class SyncResult:
        def __init__(self, values):
            self.values = values

        def get(self):
            return self.values

    class SyncPool:
        def __init__(self, processes):
            self.processes = processes

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def map_async(self, func, iterable, chunksize=None):
            assert chunksize == 1
            return SyncResult([func(item) for item in iterable])

    return SyncPool(processes)


class FlowCacheIsolationMixin:
    """lock 走 Django cache；测试替换成本地内存缓存，不依赖真实 Redis 或残留锁键。"""

    def setUp(self):
        super().setUp()
        # LocMemCache 按 name 在类级字典共享存储；每个用例用独立 name 保证从空缓存开始。
        self._orig_lock_cache = lock_module.cache
        lock_module.cache = LocMemCache(f"log-flow-lock-tests-{uuid.uuid4().hex}", {})

    def tearDown(self):
        lock_module.cache = self._orig_lock_cache
        super().tearDown()


class SamplerConstantsTests(TestCase):
    def test_three_watermark_types(self):
        self.assertEqual(WATERMARK_TYPES, ("receive_time", "process_time", "event_time"))
        self.assertEqual(TRACE_CUSTOM_TYPE, "otlp_trace")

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


class BuildStorageWindowParamsTests(TestCase):
    @override_settings(DEFAULT_NAMESPACE="default", LOG_FLOW_STORAGE_LOOKBACK_DAYS=7)
    def test_window_params_are_independent_of_collectors(self):
        now = datetime.datetime(2026, 11, 27, 12, 0, 0)
        params = build_storage_window_params(now=now)

        self.assertEqual(params["namespace"], "default")
        self.assertEqual(params["start_time"], "2026-11-21T00:00:00+08:00")
        self.assertEqual(params["end_time"], "2026-11-27T23:59:59+08:00")
        self.assertEqual(params["page"], 1)
        self.assertEqual(params["page_size"], 1)
        self.assertFalse(params["bind_system_info"])
        self.assertEqual(params["conditions"], [])

    @override_settings(LOG_FLOW_STORAGE_LOOKBACK_DAYS=7, USE_TZ=True, TIME_ZONE="Asia/Shanghai")
    def test_aware_utc_clock_uses_project_timezone_partition_day(self):
        now = datetime.datetime(2026, 11, 29, 18, 0, 0, tzinfo=datetime.timezone.utc)
        params = build_storage_window_params(now=now)
        self.assertEqual(params["start_time"], "2026-11-24T00:00:00+08:00")
        self.assertEqual(params["end_time"], "2026-11-30T23:59:59+08:00")

    @override_settings(LOG_FLOW_STORAGE_LOOKBACK_DAYS=1)
    def test_cutoff_single_partition_is_today(self):
        params = build_storage_window_params(now=datetime.datetime(2026, 11, 27, 12, 0, 0))
        self.assertEqual(params["start_time"], "2026-11-27T00:00:00+08:00")
        self.assertEqual(params["end_time"], "2026-11-27T23:59:59+08:00")

    @override_settings(LOG_FLOW_STORAGE_LOOKBACK_DAYS=7)
    def test_serializer_injects_two_sided_partition_conditions(self):
        """聚合 SQL 复用现有检索链路的分区边界与字段白名单。"""
        params = build_storage_window_params(now=datetime.datetime(2026, 11, 27, 12, 0, 0))
        serializer = CollectorSearchAllReqSerializer(data=params)

        self.assertTrue(serializer.is_valid(), serializer.errors)
        conditions = serializer.validated_data["conditions"]
        date_conditions = [item for item in conditions if item["field"]["raw_name"] == "thedate"]
        self.assertEqual([item["operator"] for item in date_conditions], ["gte", "lte"])
        self.assertEqual([item["filters"] for item in date_conditions], [["20261121"], ["20261127"]])
        ts_conditions = [item for item in conditions if item["field"]["raw_name"] == "dtEventTimeStamp"]
        self.assertEqual([item["operator"] for item in ts_conditions], ["gte", "lte"])


class DorisWatermarkSQLBuilderTests(TestCase):
    @override_settings(DEFAULT_NAMESPACE="default", LOG_FLOW_STORAGE_LOOKBACK_DAYS=7)
    def test_group_by_with_partition_conditions_and_id_scope(self):
        params = build_storage_window_params(now=datetime.datetime(2026, 11, 27, 12, 0, 0))
        serializer = CollectorSearchAllReqSerializer(data=params)
        self.assertTrue(serializer.is_valid(), serializer.errors)
        builder = DorisWatermarkSQLBuilder(
            table="test_result_table",
            conditions=serializer.validated_data["conditions"],
            sort_list=[],
            page=1,
            page_size=1,
        )
        sql = builder.build_watermark_sql([2178, 2179], WATERMARK_RECEIVE_TIME)

        self.assertIn("MAX(", sql)
        self.assertIn("bk_receive_time", sql)
        self.assertIn("GROUP BY", sql)
        self.assertIn("thedate", sql)
        self.assertIn("dtEventTimeStamp", sql)
        self.assertIn("2178", sql)
        self.assertIn("2179", sql)
        self.assertNotIn("SELECT *", sql)

    def test_empty_scope_skips_in_condition(self):
        builder = DorisWatermarkSQLBuilder(table="test_result_table", conditions=[], sort_list=[], page=1, page_size=1)
        sql = builder.build_watermark_sql([], WATERMARK_RECEIVE_TIME)
        self.assertNotIn(" IN ", sql)
        self.assertIn("GROUP BY", sql)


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
        self.assertEqual(result["watermark"], T)
        self.assertEqual(result["age_seconds"], 30)

    @mock.patch(f"{API_BK_LOG}.get_collector_tail_log.request")
    def test_tail_empty(self, mock_tail):
        mock_tail.return_value = []
        result = sample_source(make_collector())
        self.assertEqual(result["query_ok"], 1)
        self.assertIsNone(result["watermark"])
        self.assertIsNone(result["age_seconds"])

    @mock.patch(f"{API_BK_LOG}.get_collector_tail_log.request")
    def test_tail_raises(self, mock_tail):
        mock_tail.side_effect = RuntimeError("boom")
        result = sample_source(make_collector())
        self.assertEqual(result["query_ok"], 0)
        self.assertIsNone(result["watermark"])
        self.assertIsNone(result["age_seconds"])

    @mock.patch(f"{API_BK_LOG}.get_collector_tail_log.request")
    def test_tail_millisecond(self, mock_tail):
        mock_tail.return_value = [{"origin": {"time": 1794556370000}}]
        result = sample_source(make_collector())
        self.assertEqual(result["watermark"], 1794556370)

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
        self.assertEqual(result["watermark"], 1794556400)

    @mock.patch(f"{API_BK_LOG}.get_collector_tail_log.request")
    def test_no_valid_origin_time_keeps_query_ok(self, mock_tail):
        mock_tail.return_value = [
            {"origin": {"datetime": "2026-11-13 15:51:14"}},
            {"start_time": 1794556400, "time": 1794556400, "dtEventTimeStamp": 1794556400},
        ]
        result = sample_source(make_collector())
        self.assertEqual(result["query_ok"], 1)
        self.assertIsNone(result["watermark"])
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

            self.assertEqual(log_result["watermark"], T)
            self.assertEqual(otlp_result["watermark"], T + 10)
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
        result = sample_source(make_collector(), timeout=0)
        self.assertEqual(result["executed"], 0)
        self.assertIsNone(result["query_ok"])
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
        self.assertEqual(result["watermark"], 1794556274)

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
        self.assertEqual(result["watermark"], 1794556284)

    def test_v3_direct_tail_request_does_not_record_response_body(self):
        raw_body = "sensitive audit body for v3 direct tail"
        payload = [{"value": json.dumps({"localTime": "2026-12-24 16:22:42", "body": raw_body})}]
        resource = api.bk_base.get_rawdata_tail
        with (
            mock.patch.object(type(resource), "perform_request", return_value=payload),
            mock.patch("services.web.bkbase.source.get_bkbase_version", return_value=BKBaseVersion.V3),
            mock.patch(
                "services.web.bkbase.source.api.bk_base.get_rawdata_tail",
                RequestOnlyTailResource(resource),
            ),
            mock.patch(REQUEST_LOG_HANDLER, FlowRequestLogHandler),
        ):
            # 对照：__call__ 会把响应正文写进请求日志。
            resource(bk_data_id=1001)
            self.assertEqual(len(FlowRequestLogHandler.records), 1)
            self.assertIn(raw_body, repr(FlowRequestLogHandler.records))
            FlowRequestLogHandler.records.clear()

            result = sample_source(make_collector(source_platform="bk_base"), scope=make_scope(WATERMARK_PROCESS_TIME))

        self.assertEqual(FlowRequestLogHandler.records, [])
        self.assertNotIn(raw_body, repr(FlowRequestLogHandler.records))
        self.assertEqual(result["query_ok"], 1)
        self.assertIsNotNone(result["watermark"])

    @override_settings(BKBASE_API_VERSION="v4")
    def test_v4_direct_tail_request_does_not_record_response_body(self):
        raw_body = "sensitive audit body for v4 direct tail"
        payload = [json.dumps({"localTime": "2026-12-24 16:22:42", "body": raw_body})]
        resource = DataIdTail()
        collector = make_collector(source_platform="bk_base")
        collector.bkbase_v4_resources = {
            "source_raw_data_id": 1001,
            "data_id": {"kind": "DataId", "tenant": "tenant_a", "namespace": "raw_project", "name": "data_a"},
        }
        with (
            mock.patch.object(type(resource), "perform_request", return_value=payload),
            mock.patch("services.web.bkbase.source.get_bkbase_version", return_value=BKBaseVersion.V4),
            mock.patch(
                "services.web.bkbase.source.get_bkbase_context",
                return_value={"version": "v4", "tenant": "tenant_a", "namespace": "audit"},
            ),
            mock.patch(
                "services.web.bkbase.source.api.bk_base_v4.data_id_tail",
                RequestOnlyTailResource(resource),
            ),
            mock.patch(REQUEST_LOG_HANDLER, FlowRequestLogHandler),
        ):
            resource(namespace="raw_project", name="data_a")
            self.assertEqual(len(FlowRequestLogHandler.records), 1)
            self.assertIn(raw_body, repr(FlowRequestLogHandler.records))
            FlowRequestLogHandler.records.clear()

            result = sample_source(collector, scope=make_scope(WATERMARK_PROCESS_TIME))

        self.assertEqual(FlowRequestLogHandler.records, [])
        self.assertNotIn(raw_body, repr(FlowRequestLogHandler.records))
        self.assertEqual(result["query_ok"], 1)
        self.assertIsNotNone(result["watermark"])


class SampleStorageWatermarksTests(TestCase):
    """按结果表和模式分组查 Doris。"""

    @staticmethod
    def _groups(ids):
        return {WATERMARK_RECEIVE_TIME: {None: ids}}

    @override_settings(DEFAULT_NAMESPACE="default", LOG_FLOW_STORAGE_AGGREGATE_TIMEOUT=120)
    def test_one_query_returns_all_watermarks(self):
        rows = [
            {"collector_config_id": 2178, "watermark": 1794556310},
            {"collector_config_id": 2179, "watermark": 1794556310000},
        ]
        with (
            mock.patch(SAMPLER_RESULT_TABLE_ID, return_value="test_result_table"),
            mock.patch(SAMPLER_QUERY_SYNC, return_value={"list": rows}) as mock_query,
        ):
            result = sample_storage_watermarks(self._groups([2178, 2179]))

        snapshot = result[WATERMARK_RECEIVE_TIME]
        self.assertEqual(snapshot["watermarks"], {2178: 1794556310, 2179: 1794556310})
        self.assertEqual(snapshot["present_ids"], {2178, 2179})
        self.assertEqual(snapshot["failed_ids"], set())
        self.assertEqual(snapshot["mode_query_ok"], 1)
        mock_query.assert_called_once()
        self.assertEqual(mock_query.call_args.kwargs["prefer_storage"], "doris")
        self.assertEqual(mock_query.call_args.kwargs["request_timeout"], 120.0)
        sql = mock_query.call_args.args[0]
        self.assertIn("GROUP BY", sql)
        self.assertIn("thedate", sql)
        self.assertIn("2178", sql)

    @override_settings(LOG_FLOW_STORAGE_AGGREGATE_ID_BATCH=2)
    def test_large_id_set_is_batched_and_merged(self):
        responses = [
            {"list": [{"collector_config_id": 1, "watermark": 1794556310}]},
            {"list": [{"collector_config_id": 3, "watermark": 1794556300}]},
        ]
        with (
            mock.patch(SAMPLER_RESULT_TABLE_ID, return_value="test_result_table"),
            mock.patch(SAMPLER_QUERY_SYNC, side_effect=responses) as mock_query,
        ):
            result = sample_storage_watermarks(self._groups([1, 2, 3]))

        self.assertEqual(mock_query.call_count, 2)
        snapshot = result[WATERMARK_RECEIVE_TIME]
        self.assertEqual(snapshot["watermarks"], {1: 1794556310, 3: 1794556300})
        self.assertEqual(snapshot["present_ids"], {1, 3})

    @override_settings(LOG_FLOW_STORAGE_AGGREGATE_ID_BATCH=1)
    def test_batch_failure_keeps_successful_batches(self):
        with (
            mock.patch(SAMPLER_RESULT_TABLE_ID, return_value="test_result_table"),
            mock.patch(
                SAMPLER_QUERY_SYNC,
                side_effect=[{"list": [{"collector_config_id": 1, "watermark": 1794556310}]}, RuntimeError("boom")],
            ),
        ):
            result = sample_storage_watermarks(self._groups([1, 2]))

        snapshot = result[WATERMARK_RECEIVE_TIME]
        self.assertEqual(snapshot["watermarks"], {1: 1794556310})
        self.assertEqual(snapshot["failed_ids"], {2})
        self.assertEqual(snapshot["executed_ids"], {1, 2})
        self.assertEqual(snapshot["mode_query_ok"], 0)

    @override_settings(LOG_FLOW_STORAGE_AGGREGATE_ID_BATCH=1)
    def test_batch_sql_failure_is_attributed_to_ids(self):
        """SQL 出错只记这一批失败。"""
        with (
            mock.patch(SAMPLER_RESULT_TABLE_ID, return_value="test_result_table"),
            mock.patch(SAMPLER_BUILD_SQL, side_effect=["SELECT 1", RuntimeError("build boom")]),
            mock.patch(
                SAMPLER_QUERY_SYNC, return_value={"list": [{"collector_config_id": 1, "watermark": 1794556310}]}
            ),
        ):
            result = sample_storage_watermarks(self._groups([1, 2]))

        snapshot = result[WATERMARK_RECEIVE_TIME]
        self.assertEqual(snapshot["watermarks"], {1: 1794556310})
        self.assertEqual(snapshot["failed_ids"], {2})
        self.assertEqual(snapshot["executed_ids"], {1})
        self.assertEqual(snapshot["mode_query_ok"], 0)

    @override_settings(
        LOG_FLOW_STORAGE_AGGREGATE_ID_BATCH=1, LOG_FLOW_STORAGE_AGGREGATE_TIMEOUT=1, LOG_FLOW_TIME_LIMIT=1
    )
    def test_aggregate_deadline_marks_remaining_batches_failed(self):
        with (
            mock.patch(SAMPLER_RESULT_TABLE_ID, return_value="test_result_table"),
            mock.patch(SAMPLER_MONOTONIC, side_effect=[0, 0, 100, 100, 100]),
            mock.patch(SAMPLER_QUERY_SYNC) as mock_query,
        ):
            result = sample_storage_watermarks(self._groups([1, 2]))

        mock_query.assert_not_called()
        snapshot = result[WATERMARK_RECEIVE_TIME]
        self.assertEqual(snapshot["watermarks"], {})
        self.assertEqual(snapshot["failed_ids"], {1, 2})
        self.assertEqual(snapshot["executed_ids"], set())

    def test_empty_group_is_not_reported_as_success(self):
        groups = {WATERMARK_RECEIVE_TIME: {None: [1]}, WATERMARK_PROCESS_TIME: {}, WATERMARK_EVENT_TIME: {}}
        with (
            mock.patch(SAMPLER_RESULT_TABLE_ID, return_value="test_result_table"),
            mock.patch(SAMPLER_QUERY_SYNC, return_value={"list": []}),
        ):
            result = sample_storage_watermarks(groups)
        self.assertEqual(result[WATERMARK_RECEIVE_TIME]["executed"], 1)
        self.assertEqual(result[WATERMARK_RECEIVE_TIME]["mode_query_ok"], 1)
        for mode in (WATERMARK_PROCESS_TIME, WATERMARK_EVENT_TIME):
            self.assertEqual(result[mode]["executed"], 0)
            self.assertIsNone(result[mode]["mode_query_ok"])

    def test_default_plugin_failure_keeps_explicit_rt_batches(self):
        groups = {WATERMARK_RECEIVE_TIME: {"rt_a": [1], None: [2]}}
        with (
            mock.patch(SAMPLER_RESULT_TABLE_ID, side_effect=RuntimeError("no default plugin")),
            mock.patch(SAMPLER_QUERY_SYNC, return_value={"list": []}) as mock_query,
        ):
            result = sample_storage_watermarks(groups)
        snapshot = result[WATERMARK_RECEIVE_TIME]
        self.assertEqual(snapshot["failed_ids"], {2})
        self.assertEqual(snapshot["executed_ids"], {1})
        self.assertEqual(snapshot["mode_query_ok"], 0)
        self.assertEqual(mock_query.call_count, 1)
        self.assertIn("rt_a", mock_query.call_args.args[0])

    def test_empty_scope_does_not_query(self):
        with mock.patch(SAMPLER_QUERY_SYNC) as mock_query:
            self.assertEqual(sample_storage_watermarks({}), {})
            mock_query.assert_not_called()

    @override_settings(LOG_FLOW_STORAGE_AGGREGATE_TIMEOUT=120)
    def test_invalid_rows_are_skipped_but_keep_presence(self):
        rows = [
            {"collector_config_id": 2178, "watermark": 1794556310},
            {"collector_config_id": 2179, "watermark": 0},
            {"collector_config_id": "bad", "watermark": 1794556310},
            {"watermark": 1794556310},
            "not-a-dict",
        ]
        with (
            mock.patch(SAMPLER_RESULT_TABLE_ID, return_value="test_result_table"),
            mock.patch(SAMPLER_QUERY_SYNC, return_value={"list": rows}),
        ):
            result = sample_storage_watermarks(self._groups([2178]))

        snapshot = result[WATERMARK_RECEIVE_TIME]
        self.assertEqual(snapshot["watermarks"], {2178: 1794556310})
        # 2179 时间无效，但确实有数据。
        self.assertEqual(snapshot["present_ids"], {2178, 2179})

    @override_settings(LOG_FLOW_STORAGE_AGGREGATE_TIMEOUT=120)
    def test_query_failure_returns_round_level_failure(self):
        with (
            mock.patch(SAMPLER_RESULT_TABLE_ID, return_value="test_result_table"),
            mock.patch(SAMPLER_QUERY_SYNC, side_effect=RuntimeError("boom")),
        ):
            result = sample_storage_watermarks(self._groups([2178]))
        snapshot = result[WATERMARK_RECEIVE_TIME]
        self.assertEqual(snapshot["mode_query_ok"], 0)
        self.assertEqual(snapshot["failed_ids"], {2178})

    @override_settings(LOG_FLOW_STORAGE_AGGREGATE_TIMEOUT=120)
    def test_sql_build_failure_returns_round_level_failure(self):
        with mock.patch(SAMPLER_RESULT_TABLE_ID, side_effect=RuntimeError("no table")):
            result = sample_storage_watermarks(self._groups([2178]))
        snapshot = result[WATERMARK_RECEIVE_TIME]
        self.assertEqual(snapshot["mode_query_ok"], 0)
        self.assertEqual(snapshot["failed_ids"], {2178})

    def test_rt_and_mode_grouping(self):
        """不同结果表和模式分开查。"""
        groups = {
            WATERMARK_RECEIVE_TIME: {"rt_a": [1], None: [2]},
            WATERMARK_PROCESS_TIME: {"rt_b": [3]},
        }
        with (
            mock.patch(SAMPLER_RESULT_TABLE_ID, return_value="test_result_table"),
            mock.patch(SAMPLER_BUILD_SQL, side_effect=["SELECT 1", RuntimeError("build boom"), "SELECT 3"]),
            mock.patch(SAMPLER_QUERY_SYNC, return_value={"list": []}),
        ):
            result = sample_storage_watermarks(groups)
        self.assertEqual(result[WATERMARK_RECEIVE_TIME]["failed_ids"], {2})
        self.assertEqual(result[WATERMARK_PROCESS_TIME]["mode_query_ok"], 1)


class BuildStorageSampleTests(TestCase):
    def setUp(self):
        super().setUp()
        # 固定当前时间，age_seconds 才稳定。
        patcher = mock.patch(SAMPLER_NOW_SECONDS, return_value=1794556400)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_snapshot_watermark_is_used(self):
        snapshot = storage_snapshot([make_collector()])
        self.assertEqual(build_storage_sample(snapshot, make_collector(), "doris"), DORIS_SAMPLE_OK)

    def test_missing_watermark_keeps_query_ok(self):
        snapshot = storage_snapshot([make_collector()])
        snapshot["watermarks"] = {}
        self.assertEqual(
            build_storage_sample(snapshot, make_collector(), "doris"),
            {
                "watermark_type": WATERMARK_RECEIVE_TIME,
                "executed": 1,
                "query_ok": 1,
                "has_data": 1,
                "watermark": None,
                "age_seconds": None,
            },
        )

    def test_failed_batch_ids_are_marked_query_failed(self):
        snapshot = storage_snapshot([make_collector(), make_collector(collector_config_id=2179)])
        snapshot["failed_ids"] = {2178}
        self.assertEqual(
            build_storage_sample(snapshot, make_collector(), "doris"),
            {
                "watermark_type": WATERMARK_RECEIVE_TIME,
                "executed": 1,
                "query_ok": 0,
                "has_data": None,
                "watermark": None,
                "age_seconds": None,
            },
        )
        self.assertEqual(
            build_storage_sample(snapshot, make_collector(collector_config_id=2179), "doris"), DORIS_SAMPLE_OK
        )

    def test_unsupported_storage_type(self):
        snapshot = storage_snapshot([make_collector()])
        self.assertEqual(build_storage_sample(snapshot, make_collector(), "hdfs")["executed"], 0)


class BuildFlowRecordsTests(TestCase):
    def test_negative_lag_reported_as_is(self):
        collector = make_collector()
        source = dict(SOURCE_OK, watermark=1794556370)
        storage = dict(DORIS_SAMPLE_OK, watermark=1794556400)
        records = _build_flow_storage_records(collector, make_scope(), source, "doris", storage)
        metrics = records[0]["metrics"]
        self.assertEqual(metrics["log_collect_lag_seconds"], 1794556370 - 1794556400)
        self.assertEqual(metrics["log_collect_lag_source_receive_time"], 1794556370)
        self.assertEqual(records[0]["dimension"]["storage_type"], "doris")

    def test_no_storage_watermark_no_lag(self):
        collector = make_collector()
        source = dict(SOURCE_OK, watermark=1794556370)
        storage = dict(DORIS_SAMPLE_OK, watermark=None, age_seconds=None)
        metrics = _build_flow_storage_records(collector, make_scope(), source, "doris", storage)[0]["metrics"]
        self.assertNotIn("log_collect_lag_seconds", metrics)
        self.assertNotIn("log_collect_storage_receive_time", metrics)
        self.assertEqual(metrics["log_collect_storage_has_watermark"], 0)

    def test_lag_requires_both_queries_ok(self):
        collector = make_collector()
        storage = dict(DORIS_SAMPLE_OK, watermark=1794556310)
        source_failed = dict(SOURCE_FAILED, watermark=1794556370)
        records = _build_flow_storage_records(collector, make_scope(), source_failed, "doris", storage)
        self.assertNotIn("log_collect_lag_seconds", records[0]["metrics"])

        storage_failed = dict(DORIS_SAMPLE_OK, query_ok=0, watermark=1794556310)
        records = _build_flow_storage_records(collector, make_scope(), SOURCE_OK, "doris", storage_failed)
        self.assertNotIn("log_collect_lag_seconds", records[0]["metrics"])

    def test_bk_data_id_none_dimension_empty(self):
        collector = make_collector(bk_data_id=None)
        dimension = _build_flow_dimension(collector, make_scope())
        self.assertEqual(dimension["bk_data_id"], "")
        self.assertEqual(dimension["collector_config_id"], "2178")


class CollectorLogFlowCheckTests(FlowCacheIsolationMixin, TestCase):
    """整轮任务。"""

    def _use_sync_pool(self):
        patcher = mock.patch(TASK_THREAD_POOL, side_effect=sync_pool)
        mock_pool = patcher.start()
        self.addCleanup(patcher.stop)
        return mock_pool

    def _round(
        self,
        collectors,
        source=None,
        snapshot=None,
        source_side_effect=None,
        report_fails=False,
        scope=None,
    ):
        source_kwargs = (
            {"side_effect": source_side_effect} if source_side_effect else {"return_value": source or SOURCE_OK}
        )
        snapshots = snapshot if snapshot is not None else mode_snapshots(collectors)
        mock_pool = self._use_sync_pool()
        patches = [
            mock.patch(TASK_COLLECTOR_CONFIG),
            mock.patch(TASK_SAMPLE_SOURCE, **source_kwargs),
            mock.patch(TASK_STORAGE_WATERMARKS, return_value=snapshots),
            mock.patch(TASK_METRIC),
        ]
        scope_patches = [
            mock.patch(TASK_LOAD_MODE_CONTRACTS, return_value={"2178": MODE_CONTRACT}),
            mock.patch(TASK_CLASSIFY_COLLECTOR, return_value=scope or make_scope()),
        ]
        for p in scope_patches:
            p.start()
            self.addCleanup(p.stop)
        mocks = [p.start() for p in patches]
        for p in patches:
            self.addCleanup(p.stop)
        mocks[0].objects.all.return_value.exclude.return_value = collectors
        mocks[3].return_value.report.return_value = None if report_fails else {"result": ["ok"]}
        collector_log_flow_check()
        return mock_pool, *mocks

    @staticmethod
    def _groups(ids):
        return {mode: ({None: ids} if mode == WATERMARK_RECEIVE_TIME else {}) for mode in WATERMARK_TYPES}

    @override_settings(**METRIC_CONFIGURED)
    def test_pool_uses_eight_workers_and_chunksize_one(self):
        mock_pool, mock_model, _, _, _ = self._round([make_collector()])
        self.assertEqual(FLOW_SAMPLE_WORKERS, 8)
        mock_pool.assert_called_once_with(processes=8)
        mock_model.objects.all.assert_called_once_with()
        mock_model.objects.all.return_value.exclude.assert_called_once_with(custom_type=TRACE_CUSTOM_TYPE)

    @override_settings(**METRIC_CONFIGURED)
    def test_full_round_reports_all_records_and_heartbeat_in_one_batch(self):
        _, _, mock_src, mock_st, mock_metric = self._round([make_collector()])
        self.assertEqual(mock_src.call_count, 1)
        self.assertEqual(mock_st.call_count, 1)
        self.assertEqual(mock_st.call_args.args[0], self._groups([2178]))
        records = reported_records(mock_metric)
        # 1 源端 + 1 存储 + 1 接入状态 + 3 按模式 + 1 心跳
        self.assertEqual(len(records), 7)
        source_record = next(r for r in records if "log_collect_source_query_ok" in r["metrics"])
        self.assertEqual(source_record["metrics"]["log_collect_source_query_executed"], 1)
        self.assertEqual(source_record["metrics"]["log_collect_source_watermark"], 1794556370)
        self.assertEqual(source_record["metrics"]["log_collect_source_receive_time"], 1794556370)
        self.assertEqual(source_record["dimension"]["watermark_type"], WATERMARK_RECEIVE_TIME)
        storage_record = next(r for r in records if "log_collect_storage_query_ok" in r["metrics"])
        self.assertEqual(storage_record["metrics"]["log_collect_lag_seconds"], 1794556370 - 1794556310)
        self.assertEqual(storage_record["dimension"]["storage_type"], "doris")
        modes = [r for r in records if r["dimension"].get("stage") == "mode"]
        self.assertEqual(len(modes), 3)
        self.assertEqual({r["dimension"]["watermark_type"] for r in modes}, set(WATERMARK_TYPES))
        heartbeat = next(r for r in records if "log_collect_check_heartbeat" in r["metrics"])
        self.assertEqual(heartbeat["dimension"]["stage"], "round")
        self.assertNotIn("watermark_type", heartbeat["dimension"])
        self.assertEqual(heartbeat["metrics"]["log_collect_collector_total"], 1)
        self.assertEqual(heartbeat["metrics"]["log_collect_collector_failed"], 0)
        self.assertEqual(heartbeat["metrics"]["log_collect_check_heartbeat"], 1)
        self.assertEqual(heartbeat["metrics"]["log_collect_storage_round_query_ok"], 1)
        self.assertEqual(heartbeat["metrics"]["log_collect_metric_report_failed"], 0)
        # 全轮一个时间戳。
        self.assertEqual(len({call.kwargs["timestamp"] for call in mock_metric.call_args_list}), 1)

    @override_settings(**METRIC_CONFIGURED)
    def test_round_uses_soft_delete_queryset(self):
        _, mock_model, mock_src, _, mock_metric = self._round([make_collector()])
        mock_model.objects.all.assert_called_once_with()
        mock_model.objects.all.return_value.exclude.assert_called_once_with(custom_type=TRACE_CUSTOM_TYPE)
        mock_model.objects.exclude.assert_not_called()
        heartbeat = next(
            r["metrics"] for r in reported_records(mock_metric) if "log_collect_check_heartbeat" in r["metrics"]
        )
        self.assertEqual(heartbeat["log_collect_collector_total"], 1)
        self.assertEqual(mock_src.call_count, 1)

    @override_settings(**METRIC_CONFIGURED)
    def test_single_mode_failure_keeps_other_modes(self):
        snapshots = mode_snapshots([make_collector()])
        snapshots[WATERMARK_PROCESS_TIME]["mode_query_ok"] = 0
        snapshots[WATERMARK_PROCESS_TIME]["duration_seconds"] = 83.8
        _, _, _, _, mock_metric = self._round([make_collector()], snapshot=snapshots)
        records = reported_records(mock_metric)
        modes = {
            r["dimension"]["watermark_type"]: r["metrics"] for r in records if r["dimension"].get("stage") == "mode"
        }
        self.assertEqual(len(modes), 3)
        self.assertEqual(modes[WATERMARK_PROCESS_TIME]["log_collect_storage_mode_query_ok"], 0)
        self.assertEqual(modes[WATERMARK_PROCESS_TIME]["log_collect_storage_mode_duration_seconds"], 83.8)
        self.assertEqual(modes[WATERMARK_RECEIVE_TIME]["log_collect_storage_mode_query_ok"], 1)
        self.assertEqual(modes[WATERMARK_RECEIVE_TIME]["log_collect_storage_mode_duration_seconds"], 1.2)
        self.assertEqual(modes[WATERMARK_EVENT_TIME]["log_collect_storage_mode_query_ok"], 1)
        heartbeat = next(r["metrics"] for r in records if "log_collect_check_heartbeat" in r["metrics"])
        self.assertEqual(heartbeat["log_collect_storage_round_query_ok"], 0)

    @override_settings(**METRIC_CONFIGURED)
    def test_clean_status_dimension_is_reported(self):
        for status in ("unconfigured", "configuring", "ready", "failed"):
            with self.subTest(status=status):
                _, _, _, _, mock_metric = self._round([make_collector()], scope=make_scope(clean_status=status))
                access = next(r for r in reported_records(mock_metric) if r["dimension"].get("stage") == "access")
                self.assertEqual(access["dimension"]["clean_status"], status)

    @override_settings(**METRIC_CONFIGURED)
    def test_only_executed_modes_are_reported(self):
        snapshots = mode_snapshots([make_collector()])
        for mode in (WATERMARK_PROCESS_TIME, WATERMARK_EVENT_TIME):
            snapshots[mode]["executed"] = 0
            snapshots[mode]["mode_query_ok"] = None
        _, _, _, _, mock_metric = self._round([make_collector()], snapshot=snapshots)
        records = reported_records(mock_metric)
        modes = [r for r in records if r["dimension"].get("stage") == "mode"]
        self.assertEqual(len(modes), 1)
        self.assertEqual(modes[0]["dimension"]["watermark_type"], WATERMARK_RECEIVE_TIME)
        heartbeat = next(r["metrics"] for r in records if "log_collect_check_heartbeat" in r["metrics"])
        self.assertEqual(heartbeat["log_collect_storage_round_query_ok"], 1)

    @override_settings(**METRIC_CONFIGURED)
    def test_no_executed_mode_skips_round_health(self):
        snapshots = mode_snapshots([make_collector()])
        for snapshot in snapshots.values():
            snapshot["executed"] = 0
            snapshot["mode_query_ok"] = None
        _, _, _, _, mock_metric = self._round([make_collector()], snapshot=snapshots)
        records = reported_records(mock_metric)
        self.assertFalse(any(r["dimension"].get("stage") == "mode" for r in records))
        heartbeat = next(r["metrics"] for r in records if "log_collect_check_heartbeat" in r["metrics"])
        self.assertNotIn("log_collect_storage_round_query_ok", heartbeat)

    @override_settings(**METRIC_CONFIGURED)
    def test_round_reads_mode_contracts_once(self):
        collectors = [make_collector(collector_config_id=2178 + i) for i in range(10)]
        with (
            mock.patch(TASK_THREAD_POOL, side_effect=sync_pool),
            mock.patch(TASK_COLLECTOR_CONFIG) as mock_model,
            mock.patch(TASK_CLASSIFY_COLLECTOR, return_value=make_scope()),
            mock.patch(
                "services.web.databus.collector.check.log_flow_scope.GlobalMetaConfig.get", return_value={}
            ) as mock_get,
            mock.patch(TASK_SAMPLE_SOURCE, return_value=SOURCE_OK),
            mock.patch(TASK_STORAGE_WATERMARKS, return_value=mode_snapshots(collectors)),
            mock.patch(TASK_METRIC) as mock_metric,
        ):
            mock_model.objects.all.return_value.exclude.return_value = collectors
            mock_metric.return_value.report.return_value = {"result": ["ok"]}
            collector_log_flow_check()
        self.assertEqual(mock_get.call_count, 1)

    @override_settings(**METRIC_CONFIGURED)
    def test_two_plugins_in_same_mode_use_own_result_tables(self):
        collectors = [make_collector(), make_collector(collector_config_id=2179, collector_plugin_id=322)]
        plugins = [
            SimpleNamespace(collector_plugin_id=321, result_table_id="rt_a"),
            SimpleNamespace(collector_plugin_id=322, result_table_id="rt_b"),
        ]
        with mock.patch(TASK_COLLECTOR_PLUGIN) as mock_plugin:
            mock_plugin.objects.filter.return_value = plugins
            _, _, _, mock_st, _ = self._round(collectors)
        self.assertEqual(mock_st.call_args.args[0][WATERMARK_RECEIVE_TIME], {"rt_a": [2178], "rt_b": [2179]})

    @override_settings(**METRIC_CONFIGURED)
    def test_two_collectors_are_sampled_and_reported_in_one_batch(self):
        collectors = [make_collector(collector_config_id=2178 + i) for i in range(2)]
        _, _, mock_src, mock_st, mock_metric = self._round(collectors)
        self.assertEqual(mock_src.call_count, 2)
        self.assertEqual(mock_st.call_count, 1)
        self.assertEqual(mock_st.call_args.args[0], self._groups([2178, 2179]))
        self.assertEqual(len(reported_records(mock_metric)), 10)

    @override_settings(**METRIC_CONFIGURED, LOG_FLOW_SOURCE_QUERY_TIMEOUT=60)
    def test_source_timeout_is_passed_and_watermark_scope_matches(self):
        _, _, mock_src, mock_st, _ = self._round([make_collector()])
        self.assertEqual(mock_src.call_args.kwargs["timeout"], 60)
        self.assertEqual(mock_st.call_args.args[0], self._groups([2178]))

    @override_settings(**METRIC_CONFIGURED)
    def test_source_failure_keeps_storage_watermark_record(self):
        _, _, _, mock_st, mock_metric = self._round([make_collector()], source_side_effect=RuntimeError("tail boom"))
        self.assertEqual(mock_st.call_count, 1)
        records = reported_records(mock_metric)
        source_record = next(r for r in records if "log_collect_source_query_executed" in r["metrics"])
        self.assertEqual(
            source_record["metrics"],
            {"log_collect_source_query_executed": 0, "log_collect_collector_created_at": 1700000000},
        )
        storage_record = next(r for r in records if "log_collect_storage_query_executed" in r["metrics"])
        self.assertEqual(storage_record["metrics"]["log_collect_storage_query_ok"], 1)
        self.assertEqual(storage_record["metrics"]["log_collect_storage_watermark"], 1794556310)
        heartbeat = next(r for r in records if "log_collect_check_heartbeat" in r["metrics"])
        self.assertEqual(heartbeat["metrics"]["log_collect_collector_failed"], 1)
        self.assertEqual(heartbeat["metrics"]["log_collect_storage_round_query_ok"], 1)

    @override_settings(**METRIC_CONFIGURED)
    @mock.patch(f"{API_BK_LOG}.get_collector_tail_log.request")
    def test_round_counts_tail_query_failure_but_not_empty_result(self, mock_tail):
        collectors = [make_collector(collector_config_id=i) for i in (2178, 2179, 2180)]
        mock_tail.side_effect = [ReadTimeout(), [], [{"origin": {"time": 1794556370}}]]
        _, _, _, _, mock_metric = self._round(collectors, source_side_effect=sample_source)
        records = reported_records(mock_metric)
        heartbeat = next(r["metrics"] for r in records if "log_collect_check_heartbeat" in r["metrics"])
        self.assertEqual(heartbeat["log_collect_collector_total"], 3)
        self.assertEqual(heartbeat["log_collect_collector_failed"], 1)
        self.assertEqual(heartbeat["log_collect_storage_round_query_ok"], 1)
        self.assertEqual(
            [
                r["metrics"]["log_collect_source_query_ok"]
                for r in records
                if "log_collect_source_query_ok" in r["metrics"]
            ],
            [0, 1, 1],
        )
        storage = [r["metrics"] for r in records if "log_collect_storage_query_ok" in r["metrics"]]
        self.assertEqual([m["log_collect_storage_watermark"] for m in storage], [1794556310] * 3)
        self.assertEqual([m.get("log_collect_lag_seconds") for m in storage], [None, None, 60])

    @override_settings(**METRIC_CONFIGURED)
    def test_round_aggregate_failure_keeps_source_records(self):
        snapshots = mode_snapshots([make_collector()])
        snapshots[WATERMARK_RECEIVE_TIME]["failed_ids"] = {2178}
        snapshots[WATERMARK_RECEIVE_TIME]["mode_query_ok"] = 0
        _, _, _, _, mock_metric = self._round([make_collector()], snapshot=snapshots)
        records = reported_records(mock_metric)
        source_record = next(r for r in records if "log_collect_source_query_ok" in r["metrics"])
        self.assertEqual(source_record["metrics"]["log_collect_source_query_ok"], 1)
        storage_record = next(r for r in records if "log_collect_storage_query_executed" in r["metrics"])
        self.assertEqual(storage_record["metrics"]["log_collect_storage_query_ok"], 0)
        self.assertNotIn("log_collect_lag_seconds", storage_record["metrics"])
        heartbeat = next(r for r in records if "log_collect_check_heartbeat" in r["metrics"])
        self.assertEqual(heartbeat["metrics"]["log_collect_storage_round_query_ok"], 0)
        self.assertEqual(heartbeat["metrics"]["log_collect_collector_failed"], 0)

    @override_settings(**METRIC_CONFIGURED)
    def test_empty_round_reports_heartbeat_only(self):
        _, _, mock_src, mock_st, mock_metric = self._round([])
        mock_src.assert_not_called()
        mock_st.assert_not_called()
        records = reported_records(mock_metric)
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["dimension"]["stage"], "round")
        self.assertEqual(records[0]["metrics"]["log_collect_collector_total"], 0)
        self.assertNotIn("log_collect_storage_round_query_ok", records[0]["metrics"])
        self.assertFalse(any(r["dimension"].get("stage") == "mode" for r in records))

    @override_settings(**METRIC_UNCONFIGURED)
    def test_metric_skipped_when_unconfigured(self):
        _, _, _, _, mock_metric = self._round([make_collector()])
        mock_metric.assert_not_called()

    @override_settings(**METRIC_CONFIGURED)
    def test_report_failure_is_logged_and_does_not_break_round(self):
        with mock.patch(TASK_LOGGER) as mock_logger:
            _, _, _, _, mock_metric = self._round([make_collector()], report_fails=True)
            self.assertTrue(any("metric report failed" in str(call) for call in mock_logger.warning.call_args_list))
        heartbeat = next(
            r["metrics"] for r in reported_records(mock_metric) if "log_collect_check_heartbeat" in r["metrics"]
        )
        self.assertGreaterEqual(heartbeat["log_collect_metric_report_failed"], 1)

    @override_settings(**METRIC_CONFIGURED, LOG_FLOW_METRIC_CHUNK_SIZE=BKMONITOR_METRIC_MAX_BATCH_SIZE + 100)
    def test_batch_size_is_capped_at_bkm_limit(self):
        records = [
            {"target": "t", "metrics": {"log_collect_check_heartbeat": 1}, "dimension": {}}
            for _ in range(BKMONITOR_METRIC_MAX_BATCH_SIZE + 100)
        ]
        with mock.patch(TASK_METRIC) as mock_metric:
            mock_metric.return_value.report.return_value = {"result": ["ok"]}
            self.assertEqual(_report_flow_records(records, 1794556400000), 0)
        sizes = [len(call.kwargs["records"]) for call in mock_metric.call_args_list]
        self.assertEqual(sizes, [BKMONITOR_METRIC_MAX_BATCH_SIZE, 100])
        self.assertEqual({call.kwargs["timestamp"] for call in mock_metric.call_args_list}, {1794556400000})

    @override_settings(**METRIC_CONFIGURED)
    def test_work_unit_returns_failure_status(self):
        with (
            mock.patch(TASK_SAMPLE_SOURCE, side_effect=RuntimeError("boom")) as mock_src,
            mock.patch(TASK_BUILD_STORAGE_SAMPLE, return_value=DORIS_SAMPLE_OK) as mock_st,
        ):
            result = _sample_flow_collector(make_collector(), mode_snapshots([make_collector()]), {2178: make_scope()})
        self.assertTrue(result["failed"])
        self.assertEqual(len(result["records"]), 3)
        self.assertEqual(mock_src.call_count, 1)
        self.assertEqual(mock_st.call_count, len(STORAGE_TYPES))

    @override_settings(**METRIC_CONFIGURED)
    def test_result_build_exception_does_not_drop_round(self):
        collectors = [make_collector(collector_config_id=2178 + i) for i in range(2)]
        with mock.patch("services.web.databus.tasks._build_flow_storage_records", side_effect=RuntimeError("boom")):
            _, _, _, _, mock_metric = self._round(collectors)
        records = reported_records(mock_metric)
        heartbeat = next(r for r in records if "log_collect_check_heartbeat" in r["metrics"])
        self.assertEqual(heartbeat["metrics"]["log_collect_collector_total"], 2)
        self.assertEqual(heartbeat["metrics"]["log_collect_collector_failed"], 2)
        self.assertEqual(len([r for r in records if r["metrics"].get("log_collect_source_query_ok") == 1]), 2)
        self.assertFalse(
            any(
                "log_collect_storage_query_ok" in r["metrics"] and "storage_type" not in r["dimension"] for r in records
            )
        )

    @override_settings(**METRIC_CONFIGURED)
    def test_dimension_exception_does_not_forge_query_ok(self):
        with (
            mock.patch(TASK_SAMPLE_SOURCE, return_value=SOURCE_OK),
            mock.patch("services.web.databus.tasks._build_flow_dimension", side_effect=RuntimeError("dim boom")),
        ):
            result = _sample_flow_collector(make_collector(), mode_snapshots([make_collector()]), {2178: make_scope()})
        self.assertTrue(result["failed"])
        self.assertEqual(result["records"], [])

    @override_settings(**METRIC_CONFIGURED, USE_TZ=True)
    def test_map_async_inherits_activated_timezone(self):
        seen = []

        def source(collector, timeout=None, scope=None, **kwargs):
            seen.append(timezone.get_current_timezone_name())
            return SOURCE_OK

        with (
            mock.patch(TASK_COLLECTOR_CONFIG) as mock_model,
            mock.patch(TASK_LOAD_MODE_CONTRACTS, return_value={"2178": MODE_CONTRACT}),
            mock.patch(TASK_CLASSIFY_COLLECTOR, return_value=make_scope()),
            mock.patch(TASK_SAMPLE_SOURCE, side_effect=source),
            mock.patch(TASK_STORAGE_WATERMARKS, return_value=mode_snapshots([make_collector()])),
            mock.patch(TASK_METRIC) as mock_metric,
            mock.patch(
                "bk_resource.utils.thread_backend.run_func_with_local", wraps=thread_backend.run_func_with_local
            ) as mock_worker,
            timezone.override("Asia/Tokyo"),
        ):
            mock_model.objects.all.return_value.exclude.return_value = [make_collector()]
            mock_metric.return_value.report.return_value = {"result": ["ok"]}
            collector_log_flow_check()
        self.assertEqual(seen, ["Asia/Tokyo"])
        self.assertEqual(mock_worker.call_count, 1)


class FlowWatermarkModeTests(FlowCacheIsolationMixin, TestCase):
    """三种水位模式的用例。"""

    def test_three_modes_sql_and_source_fields(self):
        from services.web.query.utils.doris import DorisWatermarkSQLBuilder

        params = build_storage_window_params()
        serializer = CollectorSearchAllReqSerializer(data=params)
        serializer.is_valid(raise_exception=True)
        conditions = serializer.validated_data["conditions"]
        sqls = {
            mode: DorisWatermarkSQLBuilder(
                table="test_result_table", conditions=conditions, sort_list=[], page=1, page_size=1
            ).build_watermark_sql([2178], mode)
            for mode in WATERMARK_TYPES
        }
        self.assertIn("MAX(`bk_receive_time`)", sqls[WATERMARK_RECEIVE_TIME])
        self.assertIn("GET_JSON_STRING", sqls[WATERMARK_PROCESS_TIME])
        self.assertIn("UNIX_TIMESTAMP", sqls[WATERMARK_PROCESS_TIME])
        self.assertIn("'$.localTime'", sqls[WATERMARK_PROCESS_TIME])
        self.assertIn("MAX(`start_time`)", sqls[WATERMARK_EVENT_TIME])
        self.assertNotIn("GET_JSON_STRING", sqls[WATERMARK_RECEIVE_TIME])
        self.assertNotIn("GET_JSON_STRING", sqls[WATERMARK_EVENT_TIME])
        for sql in sqls.values():
            self.assertIn("GROUP BY", sql)
            self.assertIn("`watermark`", sql)

    def test_detect_watermark_type_from_raw_samples(self):
        scope = make_scope(None)
        scope["start_time_source_path"] = "ExtendData.start_time"
        self.assertEqual(
            detect_watermark_type([{"value": json.dumps({"localTime": "2026-12-24 16:22:42"})}], scope),
            WATERMARK_PROCESS_TIME,
        )
        self.assertEqual(
            detect_watermark_type([{"value": json.dumps({"ExtendData": {"start_time": 1794556370000}})}], scope),
            WATERMARK_EVENT_TIME,
        )
        self.assertIsNone(detect_watermark_type([{"value": "{}"}], scope))

    def test_local_time_string_parsing(self):
        self.assertIsNone(_to_seconds("2026-12-24 16:22:42"))
        seconds = _to_local_time_seconds("2026-12-24 16:22:42")
        self.assertIsInstance(seconds, int)
        self.assertGreater(seconds, 10**9)
        self.assertLess(seconds, 10**10)

    def test_invalid_raw_json_keeps_mode(self):
        scope = make_scope(WATERMARK_PROCESS_TIME)
        with mock.patch(
            "services.web.databus.collector.check.log_flow_sampler.bkbase_source.get_rawdata_tail",
            return_value=[{"value": "not-a-json"}],
        ):
            result = sample_source(make_collector(), scope=scope)
        self.assertEqual(result["watermark_type"], WATERMARK_PROCESS_TIME)
        self.assertEqual(result["has_data"], 1)
        self.assertIsNone(result["watermark"])

    def test_unregistered_source_with_start_time_gets_watermark(self):
        scope = make_scope(None)
        scope["start_time_source_path"] = "log.start_time"
        tails_result = {
            "tails": [{"value": "{\"log\": {\"start_time\": 1794556370000}}"}],
            "query_ok": 1,
            "executed": 1,
        }
        resolved, detected = resolve_watermark_type(scope, tails_result)
        self.assertEqual(detected, WATERMARK_EVENT_TIME)
        result = sample_source(make_collector(), scope=resolved, tails_result=tails_result)
        self.assertEqual(result["watermark_type"], WATERMARK_EVENT_TIME)
        self.assertEqual(result["watermark"], 1794556370)

    def test_unregistered_source_with_local_time_gets_watermark(self):
        scope = make_scope(None)
        tails_result = {
            "tails": [{"value": json.dumps({"localTime": "2026-12-24 16:22:42"})}],
            "query_ok": 1,
            "executed": 1,
        }
        resolved, detected = resolve_watermark_type(scope, tails_result)
        self.assertEqual(detected, WATERMARK_PROCESS_TIME)
        result = sample_source(make_collector(), scope=resolved, tails_result=tails_result)
        self.assertEqual(result["watermark_type"], WATERMARK_PROCESS_TIME)
        self.assertGreater(result["watermark"], 10**9)

    def test_unrecognizable_sample_keeps_no_watermark(self):
        scope = make_scope(None)
        for tails_result in (
            {"tails": [], "query_ok": 1, "executed": 1},
            {"tails": [], "query_ok": 0, "executed": 1},
            {"tails": [{"value": "not-a-json"}], "query_ok": 1, "executed": 1},
        ):
            resolved, detected = resolve_watermark_type(scope, tails_result)
            self.assertIsNone(detected)
            self.assertIsNone(resolved["watermark_type"])

    def test_no_sample_does_not_switch_mode(self):
        scope = make_scope(WATERMARK_EVENT_TIME)
        with mock.patch(
            "services.web.databus.collector.check.log_flow_sampler.bkbase_source.get_rawdata_tail",
            return_value=[],
        ):
            result = sample_source(make_collector(), scope=scope)
        self.assertEqual(result["watermark_type"], WATERMARK_EVENT_TIME)
        self.assertEqual(result["has_data"], 0)

    def test_old_receive_time_series_isolation(self):
        scope = make_scope(WATERMARK_PROCESS_TIME)
        source = dict(SOURCE_OK, watermark_type=WATERMARK_PROCESS_TIME)
        storage = dict(DORIS_SAMPLE_OK, watermark_type=WATERMARK_PROCESS_TIME)
        records = _build_flow_storage_records(make_collector(), scope, source, "doris", storage)
        self.assertNotIn("log_collect_storage_receive_time", records[0]["metrics"])
        self.assertNotIn("log_collect_lag_source_receive_time", records[0]["metrics"])


class FlowRequestTimeoutTests(TestCase):
    """单次请求超时必须落到 HTTP 层。"""

    def test_tail_serializer_accepts_budget(self):
        serializer = CollectorRequestSerializer(data={"collector_config_id": 2178, "request_timeout": 0.5})
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(serializer.validated_data["request_timeout"], 0.5)

    def test_tail_before_request_applies_budget_without_forwarding_it(self):
        kwargs = {"params": {"collector_config_id": 2178, "request_timeout": 0.5}, "timeout": 60}
        result = GetCollectorTailLog().before_request(kwargs)
        self.assertNotIn("request_timeout", result["params"])
        self.assertEqual(result["timeout"].total, 0.5)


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


class FlowScopeTests(TestCase):
    """模式契约和接入状态的用例。"""

    SCOPE_CLEAN_STATE = "services.web.databus.collector.check.log_flow_scope.bkbase_clean.clean_state"
    SCOPE_META_GET = "services.web.databus.collector.check.log_flow_scope.GlobalMetaConfig.get"

    def test_watermark_type_only_comes_from_contract(self):
        self.assertEqual(log_flow_scope.watermark_type_of(make_collector(), {}), WATERMARK_RECEIVE_TIME)
        direct = make_collector(source_platform="bk_base")
        self.assertIsNone(log_flow_scope.watermark_type_of(direct, {}))
        self.assertIsNone(log_flow_scope.watermark_type_of(direct, {"watermark_type": "unknown"}))
        self.assertEqual(
            log_flow_scope.watermark_type_of(direct, {"watermark_type": WATERMARK_PROCESS_TIME}),
            WATERMARK_PROCESS_TIME,
        )

    def test_clean_status_four_states_reported(self):
        for status in ("unconfigured", "configuring", "ready", "failed"):
            with self.subTest(status=status):
                with mock.patch(self.SCOPE_CLEAN_STATE, return_value=(status, "")):
                    self.assertEqual(log_flow_scope.clean_status_of(make_collector()), status)
        with mock.patch(self.SCOPE_CLEAN_STATE, side_effect=RuntimeError("boom")):
            self.assertEqual(log_flow_scope.clean_status_of(make_collector()), "failed")

    def test_load_mode_contract_by_collector_id(self):
        contracts = {
            "2178": {"watermark_type": WATERMARK_PROCESS_TIME, "start_time_source_path": "log.start_time"},
            "2179": {"watermark_type": WATERMARK_EVENT_TIME},
        }
        with mock.patch(self.SCOPE_META_GET, return_value=contracts) as mock_get:
            self.assertEqual(
                log_flow_scope.load_mode_contract(make_collector()),
                contracts["2178"],
            )
            self.assertEqual(
                log_flow_scope.load_mode_contract(make_collector(collector_config_id=2179)),
                contracts["2179"],
            )
            self.assertEqual(log_flow_scope.load_mode_contract(make_collector(collector_config_id=2180)), {})
        self.assertEqual(mock_get.call_args.kwargs["config_key"], LOG_FLOW_MODE_CONTRACT_KEY)

    def test_classify_collector_uses_contract(self):
        contract = {
            "watermark_type": WATERMARK_EVENT_TIME,
            "start_time_source_path": "log.start_time",
            "storage_result_table_id": "rt_a",
        }
        with (
            mock.patch(self.SCOPE_META_GET) as mock_get,
            mock.patch(self.SCOPE_CLEAN_STATE, return_value=("ready", "")),
        ):
            scope = log_flow_scope.classify_collector(make_collector(source_platform="bk_base"), mode_contract=contract)
        mock_get.assert_not_called()
        self.assertEqual(scope["watermark_type"], WATERMARK_EVENT_TIME)
        self.assertEqual(scope["start_time_source_path"], "log.start_time")
        self.assertEqual(scope["storage_result_table_id"], "rt_a")
        self.assertEqual(scope["clean_status"], "ready")

    def test_event_time_alias_path_millisecond_downgrade(self):
        scope = make_scope(WATERMARK_EVENT_TIME)
        scope["start_time_source_path"] = "ExtendData.start_time"
        raw = json.dumps({"ExtendData": {"start_time": 1794556370000}})
        with mock.patch(
            "services.web.databus.collector.check.log_flow_sampler.bkbase_source.get_rawdata_tail",
            return_value=[{"value": raw}],
        ):
            result = sample_source(make_collector(), scope=scope)
        self.assertEqual(result["watermark"], 1794556370)
        self.assertEqual(result["watermark_type"], WATERMARK_EVENT_TIME)

    def test_soft_deleted_collectors_are_not_in_queryset(self):
        from services.web.databus.models import CollectorConfig

        queryset = CollectorConfig.objects.all().exclude(custom_type=TRACE_CUSTOM_TYPE)
        sql = str(queryset.query)
        self.assertIn("is_deleted", sql)
        self.assertIn("otlp_trace", sql)


class FlowReviewFollowupTests(TestCase):
    """补充覆盖用例。"""

    CLEAN_VERSION = "services.web.bkbase.clean.get_bkbase_version"
    DIRECT_TAIL = "services.web.databus.collector.check.log_flow_sampler.bkbase_source.get_rawdata_tail"

    @staticmethod
    def _owner(binding, table_id=None, processing_id=None):
        return SimpleNamespace(
            collector_config_id=2178,
            bkbase_v4_resources=binding,
            bkbase_table_id=table_id,
            processing_id=processing_id,
        )

    def test_clean_state_v3_and_v4_lifecycle(self):
        from services.web.bkbase.constants import BKBaseVersion

        cases = [
            (BKBaseVersion.V3, {}, "rt_v3", None, "ready"),
            (BKBaseVersion.V3, {}, None, None, "unconfigured"),
            (BKBaseVersion.V4, {"clean": "clean_v4"}, "rt_v3", 123, "configuring"),
            (BKBaseVersion.V4, {"ready": True}, None, None, "ready"),
            (BKBaseVersion.V4, {"clean": "x", "clean_create_rejection": {"detail": "y"}}, None, None, "failed"),
        ]
        for version, binding, table_id, processing_id, expected in cases:
            with self.subTest(version=version, binding=binding):
                owner = self._owner(binding, table_id, processing_id)
                with mock.patch(self.CLEAN_VERSION, return_value=version):
                    self.assertEqual(log_flow_scope.clean_status_of(owner), expected)

    def test_query_failure_does_not_switch_mode(self):
        scope = make_scope(WATERMARK_EVENT_TIME)
        with mock.patch(self.DIRECT_TAIL, side_effect=RuntimeError("boom")):
            result = sample_source(make_collector(), scope=scope)
        self.assertEqual(result["watermark_type"], WATERMARK_EVENT_TIME)
        self.assertEqual(result["query_ok"], 0)

    @override_settings(LOG_FLOW_STORAGE_AGGREGATE_ID_BATCH=1, LOG_FLOW_TIME_LIMIT=2700)
    def test_three_slow_groups_share_one_deadline(self):
        groups = {
            WATERMARK_RECEIVE_TIME: {None: [1]},
            WATERMARK_PROCESS_TIME: {None: [2]},
            WATERMARK_EVENT_TIME: {None: [3]},
        }
        clock = iter([0, 0, 0, 100, 100, 1400, 1400, 1400, 1400, 1400])
        with (
            mock.patch(SAMPLER_RESULT_TABLE_ID, return_value="test_result_table"),
            # 时钟用完就一直超时，多加一次调用也不会崩。
            mock.patch(SAMPLER_MONOTONIC, side_effect=lambda: next(clock, 1400)),
            mock.patch(SAMPLER_QUERY_SYNC, return_value={"list": []}),
        ):
            result = sample_storage_watermarks(groups)
        self.assertEqual(result[WATERMARK_RECEIVE_TIME]["mode_query_ok"], 1)
        self.assertEqual(result[WATERMARK_PROCESS_TIME]["mode_query_ok"], 0)
        self.assertEqual(result[WATERMARK_EVENT_TIME]["mode_query_ok"], 0)


class DirectTailTimeoutTests(TestCase):
    """直连采样也要受单次采样超时约束。"""

    def setUp(self):
        super().setUp()
        response = mock.Mock()
        response.status_code = 200
        response.raise_for_status.return_value = None
        response.json.return_value = {
            "result": True,
            "code": "00",
            "data": [{"value": json.dumps({"localTime": "2026-12-24 16:22:42"})}],
        }
        self.response = response

    def test_v3_direct_tail_applies_http_timeout(self):
        with (
            mock.patch("services.web.bkbase.source.get_bkbase_version", return_value=BKBaseVersion.V3),
            mock.patch.object(GetRawdataTail, "build_header", return_value={}),
            mock.patch("requests.sessions.Session.get", return_value=self.response) as mock_get,
        ):
            result = sample_source(
                make_collector(source_platform="bk_base"),
                timeout=0.5,
                scope=make_scope(WATERMARK_PROCESS_TIME),
            )
        self.assertEqual(mock_get.call_args.kwargs["timeout"], 0.5)
        self.assertEqual(result["query_ok"], 1)

    @override_settings(BKBASE_API_VERSION="v4")
    def test_v4_direct_tail_applies_read_deadline(self):
        collector = make_collector(source_platform="bk_base")
        collector.bkbase_v4_resources = {
            "source_raw_data_id": 1001,
            "data_id": {"kind": "DataId", "tenant": "tenant_a", "namespace": "raw_project", "name": "data_a"},
        }
        resource = DataIdTail()
        self.response.json.return_value = {
            "result": True,
            "code": "00",
            "data": [json.dumps({"localTime": "2026-12-24 16:22:42"})],
        }
        with (
            mock.patch("services.web.bkbase.source.get_bkbase_version", return_value=BKBaseVersion.V4),
            mock.patch(
                "services.web.bkbase.source.get_bkbase_context",
                return_value={"version": "v4", "tenant": "tenant_a", "namespace": "audit"},
            ),
            mock.patch("services.web.bkbase.source.api.bk_base_v4.data_id_tail", resource),
            mock.patch.object(DataIdTail, "build_header", return_value={}),
            mock.patch("requests.sessions.Session.get", return_value=self.response) as mock_get,
        ):
            result = sample_source(collector, timeout=0.5, scope=make_scope(WATERMARK_PROCESS_TIME))
        timeout = mock_get.call_args.kwargs["timeout"]
        self.assertGreater(timeout.total, 0)
        self.assertLessEqual(timeout.total, 0.5)
        self.assertIsNone(READ_DEADLINE.get())
        self.assertEqual(result["query_ok"], 1)

    @override_settings(LOG_FLOW_SOURCE_QUERY_TIMEOUT=0.5)
    def test_v3_direct_tail_timeout_is_capped(self):
        with (
            mock.patch("services.web.bkbase.source.get_bkbase_version", return_value=BKBaseVersion.V3),
            mock.patch.object(GetRawdataTail, "build_header", return_value={}),
            mock.patch("requests.sessions.Session.get", return_value=self.response) as mock_get,
        ):
            sample_source(
                make_collector(source_platform="bk_base"),
                timeout=100,
                scope=make_scope(WATERMARK_PROCESS_TIME),
            )
        self.assertEqual(mock_get.call_args.kwargs["timeout"], 0.5)

    def test_zero_budget_skips_direct_tail(self):
        with (
            mock.patch("services.web.bkbase.source.get_bkbase_version", return_value=BKBaseVersion.V3),
            mock.patch("requests.sessions.Session.get", return_value=self.response) as mock_get,
        ):
            result = sample_source(
                make_collector(source_platform="bk_base"),
                timeout=0,
                scope=make_scope(WATERMARK_PROCESS_TIME),
            )
        mock_get.assert_not_called()
        self.assertEqual(result["executed"], 0)
        self.assertIsNone(result["query_ok"])


class FlowDetectionRoundTests(FlowCacheIsolationMixin, TestCase):
    """未登记的直连项靠有效原文样本认模式，认下后空轮和失败都不切换。"""

    @staticmethod
    def _collector():
        collector = make_collector(source_platform="bk_base")
        collector.bkbase_v4_resources = {}
        return collector

    def _scope(self, mode=None):
        scope = make_scope(mode)
        scope["start_time_source_path"] = "ExtendData.start_time"
        return scope

    def test_confirmed_mode_survives_empty_and_failed_rounds(self):
        scope = self._scope(WATERMARK_PROCESS_TIME)
        for tails_result in (
            {"tails": [], "query_ok": 1, "executed": 1},
            {"tails": [], "query_ok": 0, "executed": 1},
            {"tails": [{"value": "{}"}], "query_ok": 1, "executed": 1},
        ):
            resolved, detected = resolve_watermark_type(scope, tails_result)
            self.assertIsNone(detected)
            self.assertEqual(resolved["watermark_type"], WATERMARK_PROCESS_TIME)

    def test_confirm_watermark_types_round_trip(self):
        confirm_watermark_types({"2178": WATERMARK_PROCESS_TIME})
        self.assertEqual(
            log_flow_scope.load_mode_contract(make_collector()),
            {"watermark_type": WATERMARK_PROCESS_TIME},
        )

    @override_settings(**METRIC_CONFIGURED)
    def test_unregistered_source_is_grouped_and_stays_after_empty_round(self):
        collector = self._collector()
        sample = {
            "tails": [{"value": json.dumps({"ExtendData": {"start_time": 1794556370000}})}],
            "query_ok": 1,
            "executed": 1,
        }
        empty = {"tails": [], "query_ok": 1, "executed": 1}
        classify_patcher = mock.patch(TASK_CLASSIFY_COLLECTOR, return_value=self._scope(None))
        classify_patcher.start()
        self.addCleanup(classify_patcher.stop)
        with (
            mock.patch(TASK_THREAD_POOL, side_effect=sync_pool),
            mock.patch(TASK_COLLECTOR_CONFIG) as mock_model,
            mock.patch("services.web.databus.tasks.fetch_direct_tails", return_value=sample) as mock_tail,
            mock.patch(TASK_STORAGE_WATERMARKS, return_value=mode_snapshots([collector])) as mock_st,
            mock.patch(TASK_METRIC) as mock_metric,
        ):
            mock_model.objects.all.return_value.exclude.return_value = [collector]
            mock_metric.return_value.report.return_value = {"result": ["ok"]}
            collector_log_flow_check()
            groups = mock_st.call_args.args[0]
            self.assertEqual(list(groups[WATERMARK_EVENT_TIME].values()), [[2178]])
            records = reported_records(mock_metric)
            source_record = next(r for r in records if "log_collect_source_query_executed" in r["metrics"])
            self.assertEqual(source_record["dimension"]["watermark_type"], WATERMARK_EVENT_TIME)
            self.assertEqual(source_record["metrics"]["log_collect_source_watermark"], 1794556370)
            self.assertEqual(mock_tail.call_count, 1)

            # 后续空轮：契约已写回，真实投影直接拿到已确认模式，不靠样本再认。
            classify_patcher.stop()
            mock_tail.return_value = empty
            mock_st.reset_mock()
            mock_metric.reset_mock()
            collector_log_flow_check()
            self.assertEqual(list(mock_st.call_args.args[0][WATERMARK_EVENT_TIME].values()), [[2178]])

    @override_settings(**METRIC_CONFIGURED)
    def test_query_failure_does_not_switch_confirmed_mode(self):
        collector = self._collector()
        confirm_watermark_types({"2178": WATERMARK_EVENT_TIME})
        failed = {"tails": [], "query_ok": 0, "executed": 1}
        with (
            mock.patch(TASK_THREAD_POOL, side_effect=sync_pool),
            mock.patch(TASK_COLLECTOR_CONFIG) as mock_model,
            mock.patch("services.web.databus.tasks.fetch_direct_tails", return_value=failed),
            mock.patch(TASK_STORAGE_WATERMARKS, return_value=mode_snapshots([collector])) as mock_st,
            mock.patch(TASK_METRIC) as mock_metric,
        ):
            mock_model.objects.all.return_value.exclude.return_value = [collector]
            mock_metric.return_value.report.return_value = {"result": ["ok"]}
            collector_log_flow_check()
        self.assertEqual(list(mock_st.call_args.args[0][WATERMARK_EVENT_TIME].values()), [[2178]])
        records = reported_records(mock_metric)
        source_record = next(r for r in records if "log_collect_source_query_executed" in r["metrics"])
        self.assertEqual(source_record["dimension"]["watermark_type"], WATERMARK_EVENT_TIME)
        self.assertIsNone(source_record["metrics"].get("log_collect_source_watermark"))


class StartTimeFieldPathTests(TestCase):
    """照清洗规则读 start_time 的原文路径。"""

    @staticmethod
    def _collector(fields):
        collector = make_collector(source_platform="bk_base")
        collector.fields = fields
        return collector

    def _watermark(self, fields, raw):
        scope = log_flow_scope.classify_collector(self._collector(fields), mode_contract={})
        tails_result = {"tails": [{"value": json.dumps(raw)}], "query_ok": 1, "executed": 1}
        resolved, detected = resolve_watermark_type(scope, tails_result)
        self.assertEqual(detected, WATERMARK_EVENT_TIME)
        self.assertEqual(scope["start_time_source_path"], resolved["start_time_source_path"])
        return sample_source(self._collector(fields), scope=resolved, tails_result=tails_result)

    def test_top_level_default_path(self):
        result = self._watermark([], {"start_time": 1794556370000})
        self.assertEqual(result["watermark"], 1794556370)
        self.assertEqual(result["watermark_type"], WATERMARK_EVENT_TIME)

    def test_alias_path_from_fields(self):
        fields = [{"field_name": "start_time", "option": {"path": "ts"}}]
        self.assertEqual(self._watermark(fields, {"ts": 1794556370000})["watermark"], 1794556370)

    def test_slash_nested_path_from_fields(self):
        fields = [{"field_name": "start_time", "option": {"path": "log/start_time"}}]
        self.assertEqual(self._watermark(fields, {"log": {"start_time": 1794556370000}})["watermark"], 1794556370)

    def test_path_list_from_fields(self):
        fields = [{"field_name": "start_time", "option": {"path": ["log", "start_time"]}}]
        self.assertEqual(self._watermark(fields, {"log": {"start_time": 1794556370000}})["watermark"], 1794556370)

    def test_explicit_contract_path_still_wins(self):
        scope = log_flow_scope.classify_collector(
            self._collector([{"field_name": "start_time", "option": {"path": "ts"}}]),
            mode_contract={"start_time_source_path": "ExtendData/start_time"},
        )
        self.assertEqual(scope["start_time_source_path"], "ExtendData/start_time")
        self.assertEqual(
            _read_raw_path({"ExtendData": {"start_time": 1794556370000}}, scope["start_time_source_path"]),
            1794556370000,
        )

    def test_dot_path_still_works(self):
        self.assertEqual(_read_raw_path({"log": {"start_time": 1794556370000}}, "log.start_time"), 1794556370000)


class ReviewFollowupTests(TestCase):
    """本轮 review 的日志、识别顺序和契约保护。"""

    def test_invalid_local_time_log_has_no_raw_value(self):
        raw = "sensitive-local-time-value"
        tails_result = {"tails": [{"value": json.dumps({"localTime": raw})}], "query_ok": 1, "executed": 1}
        with mock.patch(SAMPLER_LOGGER) as mock_logger:
            detect_watermark_type(tails_result["tails"], make_scope(None), collector_config_id=2178)
            sample_source(make_collector(), scope=make_scope(WATERMARK_PROCESS_TIME), tails_result=tails_result)
        calls = mock_logger.warning.call_args_list
        self.assertNotIn(raw, repr(calls))
        self.assertEqual([c.args[2] for c in calls], [1, 1])
        self.assertTrue(all("Field => localTime" in c.args[0] for c in calls))

    def test_detect_watermark_type_is_order_independent(self):
        scope = make_scope(None)
        scope["start_time_source_path"] = "ts"
        event_time = {"value": json.dumps({"ts": 1794556370000})}
        process_time = {"value": json.dumps({"localTime": "2026-12-24 16:22:42"})}
        self.assertEqual(detect_watermark_type([event_time, process_time], scope), WATERMARK_PROCESS_TIME)
        self.assertEqual(detect_watermark_type([process_time, event_time], scope), WATERMARK_PROCESS_TIME)
        self.assertEqual(detect_watermark_type([event_time], scope), WATERMARK_EVENT_TIME)

    def test_detect_watermark_type_requires_positive_time(self):
        scope = make_scope(None)
        scope["start_time_source_path"] = "ts"
        self.assertIsNone(detect_watermark_type([{"value": json.dumps({"ts": -1})}], scope))
        self.assertIsNone(detect_watermark_type([{"value": json.dumps({"localTime": -1})}], scope))
        self.assertIsNone(detect_watermark_type([{"value": "[]"}, {"value": "null"}], scope))

    def test_confirm_watermark_types_keeps_manual_mode_and_other_fields(self):
        contracts = {"2178": {"watermark_type": WATERMARK_RECEIVE_TIME, "storage_result_table_id": "rt_a"}}
        GlobalMetaConfig.objects.update_or_create(
            config_key=LOG_FLOW_MODE_CONTRACT_KEY,
            config_level=ConfigLevelChoices.NAMESPACE.value,
            instance_key=settings.DEFAULT_NAMESPACE,
            defaults={"config_value": contracts},
        )
        confirm_watermark_types({"2178": WATERMARK_PROCESS_TIME, "2179": WATERMARK_EVENT_TIME})
        self.assertEqual(
            log_flow_scope.load_mode_contract(make_collector()),
            {"watermark_type": WATERMARK_RECEIVE_TIME, "storage_result_table_id": "rt_a"},
        )
        self.assertEqual(
            log_flow_scope.load_mode_contract(make_collector(collector_config_id=2179)),
            {"watermark_type": WATERMARK_EVENT_TIME},
        )


class ReviewRoundTests(FlowCacheIsolationMixin, TestCase):
    """非对象样本和首次识别失败时的整轮回归。"""

    @override_settings(**METRIC_CONFIGURED)
    def test_non_object_json_does_not_break_round(self):
        good = make_collector(collector_config_id=2178)
        bad = make_collector(collector_config_id=2179, source_platform="bk_base")
        bad.fields = []

        def fetch(collector, timeout=None):
            if collector.collector_config_id == 2179:
                return {"tails": [{"value": "[]"}, {"value": "null"}], "query_ok": 1, "executed": 1}
            raise AssertionError("BKLog 项不该拉直连 Tail")

        with (
            mock.patch(TASK_THREAD_POOL, side_effect=sync_pool),
            mock.patch(TASK_COLLECTOR_CONFIG) as mock_model,
            mock.patch(
                TASK_CLASSIFY_COLLECTOR,
                side_effect=lambda c, mode_contract=None: (
                    make_scope(None) if c.collector_config_id == 2179 else make_scope()
                ),
            ),
            mock.patch("services.web.databus.tasks.fetch_direct_tails", side_effect=fetch),
            mock.patch(TASK_STORAGE_WATERMARKS, return_value=mode_snapshots([good, bad])),
            mock.patch(TASK_METRIC) as mock_metric,
        ):
            mock_model.objects.all.return_value.exclude.return_value = [good, bad]
            mock_metric.return_value.report.return_value = {"result": ["ok"]}
            collector_log_flow_check()
        records = reported_records(mock_metric)
        heartbeat = next(r["metrics"] for r in records if "log_collect_check_heartbeat" in r["metrics"])
        self.assertEqual(heartbeat["log_collect_collector_total"], 2)
        self.assertEqual(len([r for r in records if r["target"] == "2178"]), 3)

    @override_settings(**METRIC_CONFIGURED)
    def test_first_round_tail_failure_still_checks_doris_then_recovers(self):
        collector = make_collector(source_platform="bk_base")
        collector.fields = []
        failed = {"tails": [], "query_ok": 0, "executed": 1}
        recovered = {
            "tails": [{"value": json.dumps({"localTime": "2026-12-24 16:22:42"})}],
            "query_ok": 1,
            "executed": 1,
        }
        with (
            mock.patch(TASK_THREAD_POOL, side_effect=sync_pool),
            mock.patch(TASK_COLLECTOR_CONFIG) as mock_model,
            mock.patch("services.web.databus.tasks.fetch_direct_tails", return_value=failed) as mock_tail,
            mock.patch(TASK_STORAGE_WATERMARKS, return_value=mode_snapshots([collector])) as mock_st,
            mock.patch(TASK_METRIC) as mock_metric,
        ):
            mock_model.objects.all.return_value.exclude.return_value = [collector]
            mock_metric.return_value.report.return_value = {"result": ["ok"]}
            collector_log_flow_check()
            self.assertEqual(list(mock_st.call_args.args[0][WATERMARK_EVENT_TIME].values()), [[2178]])
            records = reported_records(mock_metric)
            storage_record = next(
                r for r in records if r["target"] == "2178" and "log_collect_storage_query_executed" in r["metrics"]
            )
            self.assertEqual(storage_record["metrics"]["log_collect_storage_has_data"], 1)
            self.assertNotIn("log_collect_lag_seconds", storage_record["metrics"])
            self.assertNotIn("watermark_type", log_flow_scope.load_mode_contract(collector))

            mock_tail.return_value = recovered
            mock_st.reset_mock()
            mock_metric.reset_mock()
            collector_log_flow_check()
            self.assertEqual(list(mock_st.call_args.args[0][WATERMARK_PROCESS_TIME].values()), [[2178]])
            self.assertEqual(log_flow_scope.load_mode_contract(collector)["watermark_type"], WATERMARK_PROCESS_TIME)
