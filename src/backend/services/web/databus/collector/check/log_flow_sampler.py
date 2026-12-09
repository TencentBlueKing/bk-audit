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
from typing import Any, Dict, List, Optional

from bk_resource import api, resource
from blueapps.utils.logger import logger
from django.conf import settings
from django.utils import timezone

from api.bk_base.constants import StorageType
from apps.meta.utils.fields import COLLECTOR_CONFIG_ID, REPORT_TIME
from services.web.databus.constants import CustomTypeEnum
from services.web.databus.models import CollectorConfig
from services.web.query.utils.search_config import QueryConditionOperator

# 采样对象：普通采集器 + API Push；BKBase 直连待确认上报时间口径后再纳入。
SAMPLE_CUSTOM_TYPES = (CustomTypeEnum.LOG.value, CustomTypeEnum.OTLP_LOG.value)

# 首轮只落 Doris；storage_type 维度仍保留，后续扩展存储不改任务结构。
STORAGE_TYPES = (StorageType.DORIS.value,)

# 13 位毫秒阈值：>1e12 视为毫秒，毫秒有12个0，共13个数，秒有9个，共10个数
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


def build_storage_query_params(collector: CollectorConfig, now: Optional[datetime.datetime] = None) -> Dict[str, Any]:
    """按采集项和时间窗口组装日志检索请求参数。"""
    # 分区日按项目时区生成；now 供测试注入，naive 视为本地时间。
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
        "conditions": [
            {
                "field": {
                    "raw_name": COLLECTOR_CONFIG_ID.field_name,
                    "field_type": COLLECTOR_CONFIG_ID.field_type,
                    "keys": [],
                },
                "operator": QueryConditionOperator.EQ.value,
                "filters": [int(collector.collector_config_id)],
            }
        ],
        "page": 1,
        "page_size": 1,
        "bind_system_info": False,
    }


def sample_source(collector: CollectorConfig, timeout: Optional[float] = None) -> Dict[str, Any]:
    """源端：BK Log tail，取所有有效 ``origin.time`` 的 max。

    返回 ``{"query_ok": 0|1, "receive_time": int|None, "age_seconds": int|None}``。
    ``query_ok`` 只表示查询结果：接口成功但无有效水位时保留 1，不补 0。
    正文事件时间 ``start_time`` 及其派生的 ``time`` / ``dtEventTimeStamp`` 不参与计算。
    ``timeout`` 为本轮剩余时间裁剪的 HTTP 预算，缺省时沿用资源默认 TIMEOUT。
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
        # 两个资源都 many_response_data=True，返回 list（不是 {"data": [...]}）。
        # 必须走 .request()：__call__ 的 ResourceRequestLog 会以 INFO 记录 ResponseData，
        # tail 响应里的原始审计日志正文会因此进入应用日志；水位采样只需要 origin.time。
        if collector.custom_type == CustomTypeEnum.OTLP_LOG.value:
            tails = api.bk_log.get_api_push_tail_log.request(**request_kwargs) or []
        else:
            tails = api.bk_log.get_collector_tail_log.request(**request_kwargs) or []
    except Exception:  # NOCC:broad-except(单采集项失败不能中断整轮)
        logger.exception("[LogFlowSourceFailed] CollectorConfigID => %s", collector_config_id)
        return {"query_ok": 0, "receive_time": None, "age_seconds": None}

    if not tails:
        # 接口成功但无日志（含 PARTITION 不存在被吞成 [] 的情况）：不补 0、不报时间
        return {"query_ok": 1, "receive_time": None, "age_seconds": None}

    origin_times: List[int] = [
        seconds
        for seconds in (_to_seconds((item.get("origin") or {}).get("time")) for item in tails if isinstance(item, dict))
        # 有效 = 非空、可解析为数且 > 0；排除事件时间字段。
        if seconds is not None and seconds > 0
    ]
    if not origin_times:
        # 查询成功但拿不到可用上报时间：保留成功状态，缺失水位/停滞留空。
        # tail 样本可能含原始审计日志正文，只记录采集项 ID、样本数与缺失原因。
        logger.warning(
            "[LogFlowSourceNoValidOriginTime] CollectorConfigID => %s; TailLogCount => %s; Reason => %s",
            collector_config_id,
            len(tails),
            "missing or invalid origin.time",
        )
        return {"query_ok": 1, "receive_time": None, "age_seconds": None}

    receive_time = max(origin_times)
    return {"query_ok": 1, "receive_time": receive_time, "age_seconds": _now_seconds() - receive_time}


def sample_storage(collector: CollectorConfig, storage_type: str, timeout: Optional[float] = None) -> Dict[str, Any]:
    """存储端：复用日志检索链路，取窗口内最新一条日志的 ``bk_receive_time``。

    返回 ``{"query_ok": 0|1, "has_watermark": 0|1, "receive_time": int|None}``。
    ``query_ok`` 只表示查询结果：查询成功但无水位时保留 1，缺失水位/延迟留空。
    ``timeout`` 为本轮剩余时间预算，与固定上限取较小值。
    """
    if storage_type not in STORAGE_TYPES:
        logger.warning("[LogFlowStorageUnsupported] StorageType => %s", storage_type)
        return {"query_ok": 0, "has_watermark": 0, "receive_time": None}
    if timeout is not None and timeout <= 0:
        return {"query_ok": 0, "has_watermark": 0, "receive_time": None}

    query_timeout = float(settings.LOG_FLOW_STORAGE_QUERY_TIMEOUT)
    if timeout is not None:
        query_timeout = min(query_timeout, max(float(timeout), 0.001))
    params = build_storage_query_params(collector)
    params["query_timeout"] = query_timeout
    try:
        # .request() 避免 ResourceRequestLog 记录审计日志正文。
        resp = resource.query.collector_search_all.request(**params)
    except Exception:  # NOCC:broad-except(单采集项失败不能中断整轮)
        logger.exception(
            "[LogFlowStorageFailed] CollectorConfigID => %s; StorageType => %s",
            collector.collector_config_id,
            storage_type,
        )
        return {"query_ok": 0, "has_watermark": 0, "receive_time": None}

    rows = (resp or {}).get("results") or []
    receive_time = _to_seconds(rows[0].get(REPORT_TIME.field_name)) if rows and isinstance(rows[0], dict) else None
    if receive_time is None or receive_time <= 0:
        # 0 当水位会让 lag 变成数十年级假告警。
        return {"query_ok": 1, "has_watermark": 0, "receive_time": None}
    return {"query_ok": 1, "has_watermark": 1, "receive_time": receive_time}
