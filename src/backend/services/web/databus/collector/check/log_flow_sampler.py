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
from typing import Any, Dict, List, Optional, Set

from bk_resource import api
from blueapps.utils.logger import logger
from django.conf import settings
from django.utils import timezone

from api.bk_base.constants import StorageType
from apps.meta.constants import ConfigLevelChoices
from apps.meta.models import GlobalMetaConfig
from apps.meta.utils.fields import COLLECTOR_CONFIG_ID
from services.web.bkbase import query as bkbase_query
from services.web.databus.constants import COLLECTOR_PLUGIN_ID, CustomTypeEnum
from services.web.databus.models import CollectorConfig, CollectorPlugin
from services.web.query.serializers import CollectorSearchAllReqSerializer
from services.web.query.utils.doris import DorisWatermarkSQLBuilder

# 采样对象：log + otlp_log（BKBase 直连待定）
SAMPLE_CUSTOM_TYPES = (CustomTypeEnum.LOG.value, CustomTypeEnum.OTLP_LOG.value)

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


def sample_source(collector: CollectorConfig, timeout: Optional[float] = None) -> Dict[str, Any]:
    """源端 tail 取最大有效 ``origin.time``；事件时间不参与。

    返回 ``{"query_ok", "receive_time", "age_seconds"}``，成功但无水位仍为 ``query_ok=1``。
    """
    collector_config_id = collector.collector_config_id
    if timeout is not None and timeout <= 0:
        return {"query_ok": 0, "receive_time": None, "age_seconds": None}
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
        return {"query_ok": 0, "receive_time": None, "age_seconds": None}

    if not tails:
        # 成功但无日志：不补 0、不报时间
        return {"query_ok": 1, "receive_time": None, "age_seconds": None}

    origin_times: List[int] = [
        seconds
        for seconds in (_to_seconds((item.get("origin") or {}).get("time")) for item in tails if isinstance(item, dict))
        # 有效 = 非空、可解析且 > 0
        if seconds is not None and seconds > 0
    ]
    if not origin_times:
        # 只记采集项 ID、样本数与原因，不记正文
        logger.warning(
            "[LogFlowSourceNoValidOriginTime] CollectorConfigID => %s; TailLogCount => %s; Reason => %s",
            collector_config_id,
            len(tails),
            "missing or invalid origin.time",
        )
        return {"query_ok": 1, "receive_time": None, "age_seconds": None}

    receive_time = max(origin_times)
    return {"query_ok": 1, "receive_time": receive_time, "age_seconds": _now_seconds() - receive_time}


def _result_table_id(namespace: str) -> str:
    """取日志检索链路同一张结果表。"""
    collector_plugin_id = GlobalMetaConfig.get(
        config_key=COLLECTOR_PLUGIN_ID,
        config_level=ConfigLevelChoices.NAMESPACE.value,
        instance_key=namespace,
    )
    return CollectorPlugin.objects.get(collector_plugin_id=collector_plugin_id).result_table_id


def sample_storage_watermarks(collector_config_ids: List[int]) -> Dict[str, Any]:
    """整轮聚合，返回 ``{"query_ok", "watermarks", "failed_ids"}``。

    ``query_ok=0`` 表示有批次失败，由心跳单独观测，不计入 ``collector_failed``。
    """
    if not collector_config_ids:
        return {"query_ok": 1, "watermarks": {}, "failed_ids": set()}
    query_timeout = float(settings.LOG_FLOW_STORAGE_AGGREGATE_TIMEOUT)
    try:
        params = build_storage_window_params()
        serializer = CollectorSearchAllReqSerializer(data=params)
        serializer.is_valid(raise_exception=True)
        table = _result_table_id(params["namespace"])
    except Exception:  # NOCC:broad-except(整轮聚合异常不能中断采样)
        logger.exception("[LogFlowStorageWatermarksFailed] Stage => sql; IDs => %s", len(collector_config_ids))
        return {"query_ok": 0, "watermarks": {}, "failed_ids": set(collector_config_ids)}

    # 按批收窄 IN 与分组规模；当前规模下仍是一次查询
    batch_size = max(int(settings.LOG_FLOW_STORAGE_AGGREGATE_ID_BATCH), 1)
    batches = [collector_config_ids[i : i + batch_size] for i in range(0, len(collector_config_ids), batch_size)]
    # 聚合总预算取单轮上限的一半
    deadline = time.monotonic() + max(float(settings.LOG_FLOW_TIME_LIMIT) / 2, query_timeout)
    watermarks: Dict[int, int] = {}
    failed_ids: Set[int] = set()
    for batch in batches:
        if time.monotonic() >= deadline:
            logger.warning("[LogFlowStorageWatermarksFailed] Stage => deadline; IDs => %s", len(batch))
            failed_ids.update(batch)
            continue
        try:
            sql = DorisWatermarkSQLBuilder(
                table=table, conditions=serializer.validated_data["conditions"], sort_list=[], page=1, page_size=1
            ).build_watermark_sql(batch)
        except Exception:  # NOCC:broad-except(整轮聚合异常不能中断采样)
            logger.exception("[LogFlowStorageWatermarksFailed] Stage => sql; IDs => %s", len(batch))
            failed_ids.update(batch)
            continue
        try:
            resp = bkbase_query.query_sync(
                sql, prefer_storage=StorageType.DORIS.value, request_timeout=query_timeout, scene="log_flow_watermark"
            )
        except Exception:  # NOCC:broad-except(整轮聚合异常不能中断采样)
            logger.exception("[LogFlowStorageWatermarksFailed] Stage => query; IDs => %s", len(batch))
            failed_ids.update(batch)
            continue
        for row in (resp or {}).get("list") or []:
            if not isinstance(row, dict):
                continue
            receive_time = _to_seconds(row.get("receive_time"))
            try:
                collector_config_id = int(row.get(COLLECTOR_CONFIG_ID.field_name))
            except (TypeError, ValueError):
                continue
            # 0 会造成假告警
            if receive_time is None or receive_time <= 0:
                continue
            watermarks[collector_config_id] = receive_time
    return {"query_ok": 0 if failed_ids else 1, "watermarks": watermarks, "failed_ids": failed_ids}


def build_storage_sample(snapshot: Dict[str, Any], collector: CollectorConfig, storage_type: str) -> Dict[str, Any]:
    """从整轮快照取单项水位，不发起查询。"""
    if storage_type not in STORAGE_TYPES:
        logger.warning("[LogFlowStorageUnsupported] StorageType => %s", storage_type)
        return {"query_ok": 0, "has_watermark": 0, "receive_time": None}
    collector_id = int(collector.collector_config_id)
    if collector_id in snapshot["failed_ids"]:
        return {"query_ok": 0, "has_watermark": 0, "receive_time": None}
    receive_time = snapshot["watermarks"].get(collector_id)
    if receive_time is None or receive_time <= 0:
        return {"query_ok": 1, "has_watermark": 0, "receive_time": None}
    return {"query_ok": 1, "has_watermark": 1, "receive_time": receive_time}
