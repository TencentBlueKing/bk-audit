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
import time
import uuid
from types import SimpleNamespace
from unittest import mock

from django.core.cache.backends.locmem import LocMemCache
from django.test import TestCase, override_settings
from django.utils import timezone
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
    ReportMetricSerializer,
)
from core import lock as lock_module
from services.web.databus.collector.check.log_flow_sampler import (
    SAMPLE_CUSTOM_TYPES,
    STORAGE_TYPES,
    _to_seconds,
    build_storage_query_params,
    sample_source,
    sample_storage,
)
from services.web.databus.constants import SourcePlatformChoices
from services.web.databus.tasks import (
    FLOW_SAMPLE_WORKERS,
    _build_flow_dimension,
    _build_flow_records,
    _report_flow_records,
    _sample_flow_collector,
    collector_log_flow_check,
)
from services.web.query.serializers import CollectorSearchAllReqSerializer

API_BK_LOG = "services.web.databus.collector.check.log_flow_sampler.api.bk_log"
REQUEST_LOG_HANDLER = "bk_resource.base.bk_resource_settings.REQUEST_LOG_HANDLER"
SAMPLER_LOGGER = "services.web.databus.collector.check.log_flow_sampler.logger"
SAMPLER_NOW_SECONDS = "services.web.databus.collector.check.log_flow_sampler._now_seconds"
QUERY_ALL_REQUEST = "services.web.databus.collector.check.log_flow_sampler.resource.query.collector_search_all.request"
TASK_COLLECTOR_CONFIG = "services.web.databus.tasks.CollectorConfig"
TASK_LOGGER = "services.web.databus.tasks.logger"
TASK_METRIC = "services.web.databus.tasks.Metric"
TASK_SAMPLE_SOURCE = "services.web.databus.tasks.sample_source"
TASK_SAMPLE_STORAGE = "services.web.databus.tasks.sample_storage"
TASK_THREAD_POOL = "services.web.databus.tasks.ThreadPool"

METRIC_CONFIGURED = {
    "LOG_EXPORT_STATUS_DATA_ID": 1,
    "LOG_EXPORT_STATUS_ACCESS_TOKEN": "token",
}
METRIC_UNCONFIGURED = {
    "LOG_EXPORT_STATUS_DATA_ID": 0,
    "LOG_EXPORT_STATUS_ACCESS_TOKEN": "",
}
SOURCE_OK = {"query_ok": 1, "receive_time": 1794556370, "age_seconds": 30}
DORIS_OK = {"query_ok": 1, "has_watermark": 1, "receive_time": 1794556310}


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


class BuildStorageQueryParamsTests(TestCase):
    @override_settings(DEFAULT_NAMESPACE="default", LOG_FLOW_STORAGE_LOOKBACK_DAYS=7)
    def test_only_conditions_are_scenario_specific(self):
        now = datetime.datetime(2026, 11, 27, 12, 0, 0)
        params = build_storage_query_params(make_collector(), now=now)

        self.assertEqual(params["namespace"], "default")
        self.assertEqual(params["start_time"], "2026-11-21T00:00:00+08:00")
        self.assertEqual(params["end_time"], "2026-11-27T23:59:59+08:00")
        self.assertEqual(params["page"], 1)
        self.assertEqual(params["page_size"], 1)
        self.assertFalse(params["bind_system_info"])
        self.assertEqual(
            params["conditions"],
            [
                {
                    "field": {"raw_name": "collector_config_id", "field_type": "int", "keys": []},
                    "operator": "eq",
                    "filters": [2178],
                }
            ],
        )

    @override_settings(LOG_FLOW_STORAGE_LOOKBACK_DAYS=7, USE_TZ=True, TIME_ZONE="Asia/Shanghai")
    def test_aware_utc_clock_uses_project_timezone_partition_day(self):
        now = datetime.datetime(2026, 11, 29, 18, 0, 0, tzinfo=datetime.timezone.utc)
        params = build_storage_query_params(make_collector(), now=now)
        self.assertEqual(params["start_time"], "2026-11-24T00:00:00+08:00")
        self.assertEqual(params["end_time"], "2026-11-30T23:59:59+08:00")

    @override_settings(LOG_FLOW_STORAGE_LOOKBACK_DAYS=1)
    def test_cutoff_single_partition_is_today(self):
        params = build_storage_query_params(make_collector(), now=datetime.datetime(2026, 11, 27, 12, 0, 0))
        self.assertEqual(params["start_time"], "2026-11-27T00:00:00+08:00")
        self.assertEqual(params["end_time"], "2026-11-27T23:59:59+08:00")

    @override_settings(LOG_FLOW_STORAGE_LOOKBACK_DAYS=7)
    def test_query_link_injects_two_sided_partition_conditions(self):
        """分区边界与字段白名单都由现有检索链路校验，采样不再拼 SQL。"""
        params = build_storage_query_params(make_collector(), now=datetime.datetime(2026, 11, 27, 12, 0, 0))
        params["query_timeout"] = 25
        serializer = CollectorSearchAllReqSerializer(data=params)

        self.assertTrue(serializer.is_valid(), serializer.errors)
        date_conditions = [
            item for item in serializer.validated_data["conditions"] if item["field"]["raw_name"] == "thedate"
        ]
        self.assertEqual([item["operator"] for item in date_conditions], ["gte", "lte"])
        self.assertEqual([item["filters"] for item in date_conditions], [["20261121"], ["20261127"]])
        ts_conditions = [
            item for item in serializer.validated_data["conditions"] if item["field"]["raw_name"] == "dtEventTimeStamp"
        ]
        self.assertEqual([item["operator"] for item in ts_conditions], ["gte", "lte"])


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
    def test_storage_ok_with_latest_log(self):
        T2 = 1794556310
        with mock.patch(QUERY_ALL_REQUEST) as mock_query:
            mock_query.return_value = {"results": [{"bk_receive_time": T2}]}
            result = sample_storage(make_collector(), "doris")

            self.assertEqual(result, {"query_ok": 1, "has_watermark": 1, "receive_time": T2})
            mock_query.assert_called_once()
            call_kwargs = mock_query.call_args.kwargs
            self.assertEqual(call_kwargs["query_timeout"], 25)
            self.assertEqual(call_kwargs["conditions"][0]["filters"], [2178])
            self.assertEqual(call_kwargs["bind_system_info"], False)
            self.assertEqual(call_kwargs["page_size"], 1)

    @override_settings(LOG_FLOW_STORAGE_QUERY_TIMEOUT=25)
    def test_storage_timeout_is_bounded_by_round_budget(self):
        """预算取固定上限与剩余时间的较小值。"""
        with mock.patch(QUERY_ALL_REQUEST, return_value={"results": [{"bk_receive_time": 1794556310}]}) as mock_query:
            sample_storage(make_collector(), "doris", timeout=2)
            self.assertEqual(mock_query.call_args.kwargs["query_timeout"], 2.0)
            sample_storage(make_collector(), "doris", timeout=60)
            self.assertEqual(mock_query.call_args.kwargs["query_timeout"], 25.0)
            mock_query.reset_mock()
            result = sample_storage(make_collector(), "doris", timeout=0)
            self.assertEqual(result["query_ok"], 0)
            mock_query.assert_not_called()

    def test_storage_no_watermark(self):
        for results in ([], [{"bk_receive_time": None}]):
            with mock.patch(QUERY_ALL_REQUEST, return_value={"results": results}):
                result = sample_storage(make_collector(), "doris")
                self.assertEqual(result["query_ok"], 1)
                self.assertEqual(result["has_watermark"], 0)
                self.assertIsNone(result["receive_time"])

    def test_zero_or_negative_watermark_is_treated_as_missing(self):
        """0 不是有效水位，否则 lag 会变成数十年级假告警。"""
        for value in (0, -1):
            with mock.patch(QUERY_ALL_REQUEST, return_value={"results": [{"bk_receive_time": value}]}):
                result = sample_storage(make_collector(), "doris")
                self.assertEqual(result["query_ok"], 1)
                self.assertEqual(result["has_watermark"], 0)
                self.assertIsNone(result["receive_time"])

    def test_millisecond_watermark_is_normalized(self):
        with mock.patch(QUERY_ALL_REQUEST, return_value={"results": [{"bk_receive_time": 1794556310000}]}):
            self.assertEqual(sample_storage(make_collector(), "doris")["receive_time"], 1794556310)

    def test_storage_raises(self):
        with mock.patch(QUERY_ALL_REQUEST, side_effect=RuntimeError("boom")):
            result = sample_storage(make_collector(), "doris")
            self.assertEqual(result["query_ok"], 0)
            self.assertEqual(result["has_watermark"], 0)
            self.assertIsNone(result["receive_time"])

    def test_unsupported_storage_type_no_query_called(self):
        with mock.patch(QUERY_ALL_REQUEST) as mock_query:
            result = sample_storage(make_collector(), "hdfs")
            self.assertEqual(result["query_ok"], 0)
            self.assertEqual(result["has_watermark"], 0)
            mock_query.assert_not_called()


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
    """整轮任务：并发采样、失败隔离、轮末统一上报与批量上限。"""

    def setUp(self):
        super().setUp()
        self.pool_patch = mock.patch(TASK_THREAD_POOL, side_effect=sync_pool)

    def _use_sync_pool(self):
        mock_pool = self.pool_patch.start()
        self.addCleanup(self.pool_patch.stop)
        return mock_pool

    def _round(
        self,
        collectors,
        source=None,
        storage=None,
        source_side_effect=None,
        storage_side_effect=None,
        report_fails=False,
    ):
        source_kwargs = (
            {"side_effect": source_side_effect} if source_side_effect else {"return_value": source or SOURCE_OK}
        )
        storage_kwargs = (
            {"side_effect": storage_side_effect} if storage_side_effect else {"return_value": storage or DORIS_OK}
        )
        mock_pool = self._use_sync_pool()
        patches = [
            mock.patch(TASK_COLLECTOR_CONFIG),
            mock.patch(TASK_SAMPLE_SOURCE, **source_kwargs),
            mock.patch(TASK_SAMPLE_STORAGE, **storage_kwargs),
            mock.patch(TASK_METRIC),
        ]
        mocks = [p.start() for p in patches]
        for p in patches:
            self.addCleanup(p.stop)
        mocks[0].objects.filter.return_value = collectors
        mocks[3].return_value.report.return_value = None if report_fails else {"result": ["ok"]}
        collector_log_flow_check()
        return mock_pool, *mocks

    @override_settings(**METRIC_CONFIGURED)
    def test_pool_uses_eight_workers_and_chunksize_one(self):
        mock_pool, mock_model, _, _, _ = self._round([make_collector()])
        self.assertEqual(FLOW_SAMPLE_WORKERS, 8)
        mock_pool.assert_called_once_with(processes=8)
        mock_model.objects.filter.assert_called_once_with(
            source_platform=SourcePlatformChoices.BKLOG.value,
            custom_type__in=SAMPLE_CUSTOM_TYPES,
        )

    @override_settings(**METRIC_CONFIGURED)
    def test_full_round_reports_all_records_and_heartbeat_in_one_batch(self):
        _, _, mock_src, mock_st, mock_metric = self._round([make_collector()])
        self.assertEqual(mock_src.call_count, 1)
        self.assertEqual(mock_st.call_count, len(STORAGE_TYPES))
        self.assertEqual(mock_metric.call_count, 1)
        records = reported_records(mock_metric)
        self.assertEqual(len(records), 3)
        source_record = next(r for r in records if "log_collect_source_query_ok" in r["metrics"])
        self.assertEqual(
            source_record["metrics"],
            {
                "log_collect_source_query_ok": 1,
                "log_collect_source_receive_time": 1794556370,
                "log_collect_source_age_seconds": 30,
            },
        )
        storage_record = next(r for r in records if "log_collect_storage_query_ok" in r["metrics"])
        self.assertEqual(storage_record["metrics"]["log_collect_lag_seconds"], 1794556370 - 1794556310)
        self.assertEqual(storage_record["dimension"]["storage_type"], "doris")
        heartbeat = next(r for r in records if "log_collect_check_heartbeat" in r["metrics"])
        self.assertEqual(heartbeat["dimension"]["stage"], "round")
        self.assertEqual(heartbeat["metrics"]["log_collect_collector_total"], 1)
        self.assertEqual(heartbeat["metrics"]["log_collect_collector_failed"], 0)
        self.assertEqual(heartbeat["metrics"]["log_collect_check_heartbeat"], 1)

    @override_settings(**METRIC_CONFIGURED)
    def test_two_collectors_are_sampled_and_reported_in_one_batch(self):
        collectors = [make_collector(collector_config_id=2178 + i) for i in range(2)]
        _, _, mock_src, mock_st, mock_metric = self._round(collectors)
        self.assertEqual(mock_src.call_count, 2)
        self.assertEqual(mock_st.call_count, 2 * len(STORAGE_TYPES))
        self.assertEqual(mock_metric.call_count, 1)
        self.assertEqual(len(reported_records(mock_metric)), 5)

    @override_settings(**METRIC_CONFIGURED, LOG_FLOW_SOURCE_QUERY_TIMEOUT=60, LOG_FLOW_STORAGE_QUERY_TIMEOUT=25)
    def test_single_request_timeouts_are_passed(self):
        _, _, mock_src, mock_st, _ = self._round([make_collector()])
        self.assertEqual(mock_src.call_args.kwargs["timeout"], 60)
        self.assertEqual(mock_st.call_args.kwargs["timeout"], 25)

    @override_settings(**METRIC_CONFIGURED)
    def test_source_failure_does_not_skip_doris_query(self):
        _, _, _, mock_st, mock_metric = self._round([make_collector()], source_side_effect=RuntimeError("tail boom"))
        self.assertEqual(mock_st.call_count, len(STORAGE_TYPES))
        records = reported_records(mock_metric)
        source_record = next(r for r in records if "log_collect_source_query_ok" in r["metrics"])
        self.assertEqual(source_record["metrics"], {"log_collect_source_query_ok": 0})
        storage_record = next(r for r in records if "log_collect_storage_query_ok" in r["metrics"])
        self.assertEqual(storage_record["metrics"]["log_collect_storage_query_ok"], 1)
        heartbeat = next(r for r in records if "log_collect_check_heartbeat" in r["metrics"])
        self.assertEqual(heartbeat["metrics"]["log_collect_collector_failed"], 1)

    @override_settings(**METRIC_CONFIGURED)
    def test_storage_failure_keeps_source_record(self):
        _, _, _, _, mock_metric = self._round([make_collector()], storage_side_effect=RuntimeError("doris boom"))
        records = reported_records(mock_metric)
        self.assertEqual(len(records), 3)
        source_record = next(r for r in records if "log_collect_source_query_ok" in r["metrics"])
        self.assertEqual(source_record["metrics"]["log_collect_source_query_ok"], 1)
        storage_record = next(r for r in records if "log_collect_storage_query_ok" in r["metrics"])
        self.assertEqual(storage_record["metrics"]["log_collect_storage_query_ok"], 0)
        heartbeat = next(r for r in records if "log_collect_check_heartbeat" in r["metrics"])
        self.assertEqual(heartbeat["metrics"]["log_collect_collector_failed"], 1)

    @override_settings(**METRIC_CONFIGURED)
    def test_one_collector_timeout_does_not_block_others(self):
        """一个采集项持续超时，其他采集项仍能完成 Doris 查询并上报。"""
        collectors = [make_collector(collector_config_id=2178 + i) for i in range(3)]

        def slow_source(collector, timeout=None):
            if collector.collector_config_id == 2178:
                time.sleep(0.05)
                raise ReadTimeout("tail timeout")
            return SOURCE_OK

        with (
            mock.patch(TASK_COLLECTOR_CONFIG) as mock_model,
            mock.patch(TASK_SAMPLE_SOURCE, side_effect=slow_source),
            mock.patch(TASK_SAMPLE_STORAGE, return_value=DORIS_OK) as mock_st,
            mock.patch(TASK_METRIC) as mock_metric,
        ):
            mock_model.objects.filter.return_value = collectors
            mock_metric.return_value.report.return_value = {"result": ["ok"]}
            collector_log_flow_check()

            self.assertEqual(mock_st.call_count, 3)
            queried = sorted(call.args[0].collector_config_id for call in mock_st.call_args_list)
            self.assertEqual(queried, [2178, 2179, 2180])
            self.assertEqual(mock_metric.call_count, 1)
            records = reported_records(mock_metric)
            self.assertEqual(len(records), 7)
            ok_storage = [r for r in records if r["metrics"].get("log_collect_storage_query_ok") == 1]
            self.assertEqual(len(ok_storage), 3)
            heartbeat = next(r for r in records if "log_collect_check_heartbeat" in r["metrics"])
            self.assertEqual(heartbeat["metrics"]["log_collect_collector_failed"], 1)

    @override_settings(**METRIC_CONFIGURED)
    def test_empty_round_reports_heartbeat_only(self):
        _, _, mock_src, mock_st, mock_metric = self._round([])
        mock_src.assert_not_called()
        mock_st.assert_not_called()
        self.assertEqual(mock_metric.call_count, 1)
        records = reported_records(mock_metric)
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["metrics"]["log_collect_collector_total"], 0)

    @override_settings(**METRIC_UNCONFIGURED)
    def test_metric_skipped_when_unconfigured(self):
        _, _, _, _, mock_metric = self._round([make_collector()])
        mock_metric.assert_not_called()

    @override_settings(**METRIC_CONFIGURED)
    def test_report_failure_is_logged_and_does_not_break_round(self):
        with mock.patch(TASK_LOGGER) as mock_logger:
            _, _, _, _, mock_metric = self._round([make_collector()], report_fails=True)
            self.assertEqual(mock_metric.return_value.report.call_count, 1)
            self.assertTrue(any("metric report failed" in str(call) for call in mock_logger.warning.call_args_list))

    @override_settings(**METRIC_CONFIGURED, LOG_FLOW_METRIC_CHUNK_SIZE=BKMONITOR_METRIC_MAX_BATCH_SIZE + 100)
    def test_batch_size_is_capped_at_bkm_limit(self):
        records = [
            {"target": "t", "metrics": {"log_collect_check_heartbeat": 1}, "dimension": {}}
            for _ in range(BKMONITOR_METRIC_MAX_BATCH_SIZE + 100)
        ]
        with mock.patch(TASK_METRIC) as mock_metric:
            mock_metric.return_value.report.return_value = {"result": ["ok"]}
            self.assertEqual(_report_flow_records(records), 0)
        sizes = [len(call.kwargs["records"]) for call in mock_metric.call_args_list]
        self.assertEqual(sizes, [BKMONITOR_METRIC_MAX_BATCH_SIZE, 100])

    @override_settings(**METRIC_CONFIGURED)
    def test_work_unit_returns_failure_status(self):
        with (
            mock.patch(TASK_SAMPLE_SOURCE, side_effect=RuntimeError("boom")) as mock_src,
            mock.patch(TASK_SAMPLE_STORAGE, return_value=DORIS_OK) as mock_st,
        ):
            result = _sample_flow_collector(make_collector())
        self.assertTrue(result["failed"])
        self.assertEqual(len(result["records"]), 2)
        self.assertEqual(mock_src.call_count, 1)
        self.assertEqual(mock_st.call_count, len(STORAGE_TYPES))

    @override_settings(**METRIC_CONFIGURED)
    def test_result_build_exception_does_not_drop_round(self):
        """采样调用之外的异常也不得中断整轮或吞掉心跳。"""
        collectors = [make_collector(collector_config_id=2178 + i) for i in range(2)]
        with mock.patch("services.web.databus.tasks._build_flow_records", side_effect=RuntimeError("assemble boom")):
            _, _, _, _, mock_metric = self._round(collectors)

        records = reported_records(mock_metric)
        heartbeat = next(r for r in records if "log_collect_check_heartbeat" in r["metrics"])
        self.assertEqual(heartbeat["metrics"]["log_collect_collector_total"], 2)
        self.assertEqual(heartbeat["metrics"]["log_collect_collector_failed"], 2)
        self.assertEqual(mock_metric.call_count, 1)
        self.assertEqual(len([r for r in records if r["metrics"].get("log_collect_source_query_ok") == 1]), 2)
        self.assertFalse(
            any(
                "log_collect_storage_query_ok" in r["metrics"] and "storage_type" not in r["dimension"] for r in records
            )
        )

    @override_settings(**METRIC_CONFIGURED)
    def test_dimension_exception_does_not_forge_query_ok(self):
        """组装异常只计入 collector_failed，不伪造维度不全的 query_ok=0 样本。"""
        with mock.patch("services.web.databus.tasks._build_flow_dimension", side_effect=RuntimeError("dim boom")):
            result = _sample_flow_collector(make_collector())
        self.assertTrue(result["failed"])
        self.assertEqual(result["records"], [])

    @override_settings(**METRIC_CONFIGURED, USE_TZ=True)
    def test_map_async_inherits_activated_timezone(self):
        seen = []

        def source(collector, timeout=None):
            seen.append(timezone.get_current_timezone_name())
            return SOURCE_OK

        with (
            mock.patch(TASK_COLLECTOR_CONFIG) as mock_model,
            mock.patch(TASK_SAMPLE_SOURCE, side_effect=source),
            mock.patch(TASK_SAMPLE_STORAGE, return_value=DORIS_OK),
            mock.patch(TASK_METRIC) as mock_metric,
            timezone.override("Asia/Tokyo"),
        ):
            mock_model.objects.filter.return_value = [make_collector()]
            mock_metric.return_value.report.return_value = {"result": ["ok"]}
            collector_log_flow_check()
        self.assertEqual(seen, ["Asia/Tokyo"])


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
