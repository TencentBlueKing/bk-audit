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
either express or implied. See the License for the specific language
governing permissions and limitations under the License.
We undertake not to change the open source license (MIT license) applicable
to the current version of the project delivered to anyone in the future.
"""

import datetime
import json
import re
import time
from typing import Any, Dict, List, Optional

from bk_resource import api
from blueapps.utils.logger import logger
from django.conf import settings
from django.utils import timezone

from api.bk_base.constants import StorageType
from apps.meta.constants import ConfigLevelChoices
from apps.meta.models import GlobalMetaConfig
from apps.meta.utils.fields import COLLECTOR_CONFIG_ID
from core.constants import DEFAULT_JSON_EXPAND_SEPARATOR
from services.web.bkbase import query as bkbase_query
from services.web.bkbase import source as bkbase_source
from services.web.databus.collector.check.log_flow_scope import (
    WATERMARK_EVENT_TIME,
    WATERMARK_PROCESS_TIME,
    WATERMARK_RECEIVE_TIME,
    classify_collector,
)
from services.web.databus.constants import COLLECTOR_PLUGIN_ID, CustomTypeEnum
from services.web.databus.models import CollectorConfig, CollectorPlugin
from services.web.query.serializers import CollectorSearchAllReqSerializer
from services.web.query.utils.doris import DorisWatermarkSQLBuilder

# 首轮只落 Doris，storage_type 维度保留
STORAGE_TYPES = (StorageType.DORIS.value,)

# 13 位毫秒阈值
_MILLISECOND_THRESHOLD = 10**12


def _to_seconds(value: Any) -> Optional[int]:
    """统一成 10 位 unix 秒；13 位毫秒降级为秒。"""
    if value is None or value == "":
        return None
    try:
        seconds = int(float(value))
    except (TypeError, ValueError):
        return None
    return seconds // 1000 if seconds > _MILLISECOND_THRESHOLD else seconds


def _now_seconds() -> int:
    return int(time.time())


def _sample(mode, executed=0, query_ok=None, has_data=None, watermark=None, age_seconds=None) -> Dict[str, Any]:
    """采样结果；不知道的留空，不补 0。"""
    return {
        "watermark_type": mode,
        "executed": executed,
        "query_ok": query_ok,
        "has_data": has_data,
        "watermark": watermark,
        "age_seconds": age_seconds,
    }


def _valid_seconds(values) -> List[int]:
    return [value for value in values if value is not None and value > 0]


def _to_local_time_seconds(value: Any) -> Optional[int]:
    """把 localTime 日期串按项目时区转成 Unix 秒。"""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)) or (isinstance(value, str) and value.isdecimal()):
        return _to_seconds(value)
    try:
        parsed = datetime.datetime.strptime(str(value), "%Y-%m-%d %H:%M:%S")
        aware = timezone.make_aware(parsed, timezone.get_current_timezone())
        return int(aware.timestamp())
    except (TypeError, ValueError, OverflowError):
        return None


def _parse_tail_raw(item) -> Optional[Dict[str, Any]]:
    """只认对象 JSON，坏原文和非对象样本直接跳过。"""
    try:
        raw = json.loads(item.get("value") or "{}") if isinstance(item, dict) else {}
    except (TypeError, ValueError):
        return None
    return raw if isinstance(raw, dict) else None


def _log_invalid_local_time(collector_config_id, count):
    # 只记字段名、原因和次数，不记原文。
    if count:
        logger.warning(
            "[LogFlowLocalTimeInvalid] CollectorConfigID => %s; Field => localTime; "
            "Reason => unparsable datetime; Count => %s",
            collector_config_id,
            count,
        )


def _read_raw_path(raw: Dict[str, Any], path) -> Any:
    """按清洗规则的路径取原文值，斜杠和点都能拆。"""
    if not path:
        return None
    if isinstance(path, (list, tuple)):
        keys = [str(key) for key in path]
    else:
        separator = re.escape(DEFAULT_JSON_EXPAND_SEPARATOR)
        keys = [key for key in re.split(f"[{separator}.]", str(path)) if key]
    current: Any = raw
    for key in keys:
        if not isinstance(current, dict):
            return None
        current = current.get(key)
    return current


def build_storage_window_params(now: Optional[datetime.datetime] = None) -> Dict[str, Any]:
    """窗口参数；分区边界由 serializer 注入。"""
    # 分区日按项目时区生成；now 供测试注入。
    today = now or datetime.datetime.now(tz=timezone.get_current_timezone())
    today = (
        today.astimezone(timezone.get_current_timezone())
        if today.tzinfo is not None
        else timezone.make_aware(today, timezone.get_current_timezone())
    )
    lookback_days = max(settings.LOG_FLOW_STORAGE_LOOKBACK_DAYS - 1, 0)
    start = (today - datetime.timedelta(days=lookback_days)).replace(hour=0, minute=0, second=0, microsecond=0)
    end = today.replace(hour=23, minute=59, second=59, microsecond=0)
    return {
        "namespace": settings.DEFAULT_NAMESPACE,
        "start_time": start.isoformat(),
        "end_time": end.isoformat(),
        "conditions": [],
        "page": 1,
        "page_size": 1,
        "bind_system_info": False,
    }


def _sample_bklog_source(collector, timeout: Optional[float]) -> Dict[str, Any]:
    """取 Tail 里最大的有效 origin.time。"""
    collector_config_id = collector.collector_config_id
    if timeout is not None and timeout <= 0:
        return _sample(WATERMARK_RECEIVE_TIME)  # 预算耗尽 = 未执行
    request_kwargs: Dict[str, Any] = {"collector_config_id": collector_config_id}
    if timeout is not None:
        request_kwargs["request_timeout"] = min(
            max(float(settings.LOG_FLOW_SOURCE_QUERY_TIMEOUT), 0.001), max(float(timeout), 0.001)
        )
    try:
        # 必须走 .request()：__call__ 会把 tail 原始正文写进应用日志。
        if collector.custom_type == CustomTypeEnum.OTLP_LOG.value:
            tails = api.bk_log.get_api_push_tail_log.request(**request_kwargs) or []
        else:
            tails = api.bk_log.get_collector_tail_log.request(**request_kwargs) or []
    except Exception:  # NOCC:broad-except(单采集项失败不能中断整轮)
        logger.exception("[LogFlowSourceFailed] CollectorConfigID => %s", collector_config_id)
        return _sample(WATERMARK_RECEIVE_TIME, executed=1, query_ok=0)

    if not tails:
        return _sample(WATERMARK_RECEIVE_TIME, executed=1, query_ok=1, has_data=0)
    origin_times = _valid_seconds(
        _to_seconds((item.get("origin") or {}).get("time")) for item in tails if isinstance(item, dict)
    )
    if not origin_times:
        logger.warning(
            "[LogFlowSourceNoValidOriginTime] CollectorConfigID => %s; TailLogCount => %s; Reason => %s",
            collector_config_id,
            len(tails),
            "missing or invalid origin.time",
        )
        return _sample(WATERMARK_RECEIVE_TIME, executed=1, query_ok=1, has_data=1)
    watermark = max(origin_times)
    return _sample(
        WATERMARK_RECEIVE_TIME,
        executed=1,
        query_ok=1,
        has_data=1,
        watermark=watermark,
        age_seconds=_now_seconds() - watermark,
    )


def fetch_direct_tails(collector, timeout: Optional[float] = None) -> Dict[str, Any]:
    """并发阶段只拉一次 Tail，后面识别和取值都复用这批样本。"""
    if timeout is not None and timeout <= 0:
        return {"tails": [], "query_ok": None, "executed": 0}
    request_timeout = None
    if timeout is not None:
        request_timeout = min(max(float(settings.LOG_FLOW_SOURCE_QUERY_TIMEOUT), 0.001), max(float(timeout), 0.001))
    try:
        # 走 .request()，原文不进日志。
        tails = (
            bkbase_source.get_rawdata_tail(
                owner=collector,
                bk_data_id=collector.bk_data_id,
                request_only=True,
                request_timeout=request_timeout,
            )
            or []
        )
        return {"tails": tails, "query_ok": 1, "executed": 1}
    except Exception:  # NOCC:broad-except(单采集项失败不能中断整轮)
        logger.exception("[LogFlowDirectSourceFailed] CollectorConfigID => %s", collector.collector_config_id)
        return {"tails": [], "query_ok": 0, "executed": 1}


def detect_watermark_type(tails, scope: Dict[str, Any], collector_config_id=None) -> Optional[str]:
    """整批样本扫完再定模式；处理时间优先，事件时间只当候选。"""
    has_process, has_event, invalid_local_time = False, False, 0
    path = scope.get("start_time_source_path")
    for item in tails:
        raw = _parse_tail_raw(item)
        if raw is None:
            continue
        value = raw.get("localTime")
        local_time = _to_local_time_seconds(value)
        if local_time is not None and local_time > 0:
            has_process = True
        elif value not in (None, ""):
            invalid_local_time += 1
        start_time = _to_seconds(_read_raw_path(raw, path)) if path else None
        if start_time is not None and start_time > 0:
            has_event = True
    _log_invalid_local_time(collector_config_id, invalid_local_time)
    if has_process:
        return WATERMARK_PROCESS_TIME
    return WATERMARK_EVENT_TIME if has_event else None


def resolve_watermark_type(scope: Dict[str, Any], tails_result: Dict[str, Any]) -> tuple:
    """已确认模式不切换；空样本、查询失败、字段缺失都不认新模式。"""
    if scope["watermark_type"] is not None or tails_result["query_ok"] != 1:
        return scope, None
    mode = detect_watermark_type(tails_result["tails"], scope)
    if mode is None:
        return scope, None
    return dict(scope, watermark_type=mode), mode


def _sample_direct_source(
    collector, scope: Dict[str, Any], timeout: Optional[float] = None, tails_result: Optional[Dict[str, Any]] = None
) -> Dict[str, Any]:
    """直连源端按模式取原文时间。"""
    mode = scope["watermark_type"]
    tails_result = tails_result if tails_result is not None else fetch_direct_tails(collector, timeout)
    if not tails_result["executed"]:
        return _sample(mode)
    if tails_result["query_ok"] == 0:
        return _sample(mode, executed=1, query_ok=0)
    tails = tails_result["tails"]
    if not tails:
        return _sample(mode, executed=1, query_ok=1, has_data=0)
    if mode is None:
        # 没认出模式：只报有没有数据，不取时间。
        return _sample(None, executed=1, query_ok=1, has_data=int(bool(tails)))
    values = []
    invalid_local_time = 0
    for item in tails:
        raw = _parse_tail_raw(item)
        if raw is None:
            values.append(None)
            continue
        if mode == WATERMARK_PROCESS_TIME:
            # 取原文里的 localTime。
            value = raw.get("localTime")
            seconds = _to_local_time_seconds(value)
            if seconds is None and value not in (None, ""):
                invalid_local_time += 1
            values.append(seconds)
        else:
            values.append(_to_seconds(_read_raw_path(raw, scope.get("start_time_source_path"))))
    _log_invalid_local_time(collector.collector_config_id, invalid_local_time)
    seconds = _valid_seconds(values)
    if not seconds:
        return _sample(mode, executed=1, query_ok=1, has_data=1)  # 无水位，模式不变
    watermark = max(seconds)
    return _sample(
        mode, executed=1, query_ok=1, has_data=1, watermark=watermark, age_seconds=_now_seconds() - watermark
    )


def sample_source(
    collector: CollectorConfig,
    timeout: Optional[float] = None,
    scope: Optional[Dict[str, Any]] = None,
    tails_result: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """按模式取源端水位。"""
    scope = scope or classify_collector(collector)
    if scope["watermark_type"] == WATERMARK_RECEIVE_TIME:
        return _sample_bklog_source(collector, timeout)
    return _sample_direct_source(collector, scope, timeout, tails_result)


def _result_table_id(namespace: str) -> str:
    """取日志检索链路同一张结果表。"""
    collector_plugin_id = GlobalMetaConfig.get(
        config_key=COLLECTOR_PLUGIN_ID,
        config_level=ConfigLevelChoices.NAMESPACE.value,
        instance_key=namespace,
    )
    return CollectorPlugin.objects.get(collector_plugin_id=collector_plugin_id).result_table_id


def sample_storage_watermarks(groups: Dict[str, Dict[str, List[int]]]) -> Dict[str, Any]:
    """按结果表和模式分组查 Doris，一组坏了不影响别组。"""
    snapshots: Dict[str, Any] = {}
    # 三组共用一份预算。
    deadline = time.monotonic() + max(
        float(settings.LOG_FLOW_TIME_LIMIT) / 2, float(settings.LOG_FLOW_STORAGE_AGGREGATE_TIMEOUT)
    )
    for mode, by_rt in groups.items():
        started = time.monotonic()
        snapshot = {
            "watermark_type": mode,
            "query_ok": 1,
            "watermarks": {},
            "present_ids": set(),
            "failed_ids": set(),
            "executed_ids": set(),
            "duration_seconds": 0,
            "executed": int(bool(by_rt)),
            "mode_query_ok": 1 if by_rt else None,
        }
        snapshots[mode] = snapshot
        if not by_rt:
            continue
        try:
            params = build_storage_window_params()
            serializer = CollectorSearchAllReqSerializer(data=params)
            serializer.is_valid(raise_exception=True)
        except Exception:  # NOCC:broad-except(单组异常不影响其他组)
            ids = [cid for cids in by_rt.values() for cid in cids]
            logger.exception("[LogFlowStorageGroupFailed] Stage => sql; Mode => %s; IDs => %s", mode, len(ids))
            snapshot.update(query_ok=0, mode_query_ok=0, failed_ids=set(ids))
            continue
        batch_size = max(int(settings.LOG_FLOW_STORAGE_AGGREGATE_ID_BATCH), 1)
        # 一张表一组 SQL。
        batches = [
            (table, cids[i : i + batch_size]) for table, cids in by_rt.items() for i in range(0, len(cids), batch_size)
        ]
        # 只有真要回退时才解析默认插件，别让它连累已有明确 RT 的批。
        default_table = None
        if any(table is None for table, _ in batches):
            try:
                default_table = _result_table_id(params["namespace"])
            except Exception:  # NOCC:broad-except(仅影响需要回退的批)
                logger.exception("[LogFlowStorageGroupFailed] Stage => default_table; Mode => %s", mode)
        for table, batch in batches:
            table = table or default_table
            if table is None:
                snapshot["failed_ids"].update(batch)
                continue
            if time.monotonic() >= deadline:
                logger.warning("[LogFlowStorageGroupFailed] Stage => deadline; IDs => %s", len(batch))
                snapshot["failed_ids"].update(batch)
                continue
            try:
                sql = DorisWatermarkSQLBuilder(
                    table=table, conditions=serializer.validated_data["conditions"], sort_list=[], page=1, page_size=1
                ).build_watermark_sql(
                    batch, mode
                )  # 只在 process_time 组生成 JSON 表达式
            except Exception:  # NOCC:broad-except(单组异常不影响其他组)
                logger.exception("[LogFlowStorageGroupFailed] Stage => build; IDs => %s", len(batch))
                snapshot["failed_ids"].update(batch)
                continue
            snapshot["executed_ids"].update(batch)  # 发起查询即算执行过
            try:
                resp = bkbase_query.query_sync(
                    sql,
                    prefer_storage=StorageType.DORIS.value,
                    request_timeout=float(settings.LOG_FLOW_STORAGE_AGGREGATE_TIMEOUT),
                    scene="log_flow_watermark",
                )
            except Exception:  # NOCC:broad-except(单组异常不影响其他组)
                logger.exception("[LogFlowStorageGroupFailed] Stage => query; IDs => %s", len(batch))
                snapshot["failed_ids"].update(batch)
                continue
            for row in (resp or {}).get("list") or []:
                if not isinstance(row, dict):
                    continue
                try:
                    cid = int(row.get(COLLECTOR_CONFIG_ID.field_name))
                except (TypeError, ValueError):
                    continue
                # 有分组行就是有数据。
                snapshot["present_ids"].add(cid)
                watermark = _to_seconds(row.get("watermark"))
                if watermark is None or watermark <= 0:
                    continue
                snapshot["watermarks"][cid] = watermark
        if snapshot["failed_ids"]:
            snapshot.update(query_ok=0, mode_query_ok=0)
        snapshot["duration_seconds"] = round(time.monotonic() - started, 2)
    return snapshots


def build_storage_sample(snapshot: Dict[str, Any], collector: CollectorConfig, storage_type: str) -> Dict[str, Any]:
    """从快照查一个采集项，不再查库。"""
    mode = snapshot["watermark_type"]
    if storage_type not in STORAGE_TYPES:
        logger.warning("[LogFlowStorageUnsupported] StorageType => %s", storage_type)
        return _sample(mode)
    collector_id = int(collector.collector_config_id)
    if collector_id not in snapshot["executed_ids"]:
        return _sample(mode)
    if collector_id in snapshot["failed_ids"]:
        return _sample(mode, executed=1, query_ok=0)
    watermark = snapshot["watermarks"].get(collector_id)
    return _sample(
        mode,
        executed=1,
        query_ok=1,
        has_data=int(collector_id in snapshot["present_ids"]),
        watermark=watermark,
        age_seconds=_now_seconds() - watermark if watermark is not None else None,
    )
