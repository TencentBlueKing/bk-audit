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
import re
import time
from typing import Any, Dict, List, Optional

from bk_resource import api
from blueapps.utils.logger import logger
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.utils import timezone

from api.bk_base.constants import StorageType
from services.web.bkbase import clean as bkbase_clean
from services.web.bkbase.exceptions import BKBaseResourceMappingError
from services.web.databus.constants import CustomTypeEnum
from services.web.databus.models import CollectorConfig, CollectorPlugin

# 采样对象：普通采集器 + API Push；BKBase 直连待确认上报时间口径后再纳入。
SAMPLE_CUSTOM_TYPES = (CustomTypeEnum.LOG.value, CustomTypeEnum.OTLP_LOG.value)

# 首轮只落 Doris；storage_type 维度仍保留，后续扩展存储不改任务结构。
STORAGE_TYPES = (StorageType.DORIS.value,)

# 结果表 ID 白名单：项目内 CollectorPlugin 结果表为单段（<biz>_<name>）或两段（<db>.<table>）。
_TABLE_ID_PATTERN = re.compile(r"^[A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)?$")

# 13 位毫秒阈值：>1e12 视为毫秒，毫秒有12个0，共13个数，秒有9个，共10个数
_MILLISECOND_THRESHOLD = 10**12


def _to_seconds(value: Any) -> Optional[int]:
    """统一成 10 位 unix 秒。
    BKBase 的 max() 结果可能是 int / float / str 全部容错；个别环境给出 13 位毫秒时降级为秒。
    """
    if value is None or value == "":
        return None
    try:
        seconds = int(float(value))
    except (TypeError, ValueError):
        return None
    return seconds // 1000 if seconds > _MILLISECOND_THRESHOLD else seconds


def _now_seconds() -> int:
    return int(time.time())


def get_result_table_id(collector: CollectorConfig) -> Optional[str]:
    """由采集插件读取当前版本绑定的结果表；缺失或绑定未就绪即无法查存储。"""
    plugin = CollectorPlugin.objects.filter(collector_plugin_id=collector.collector_plugin_id).first()
    if plugin is None:
        return None
    try:
        # V3 返回 bkbase_table_id，V4 返回 bkbase_v4_resources 里的实际逻辑表绑定
        # 不能再用插件名推导 result_table_id（绑定表名可能与之不同）
        return bkbase_clean.result_table_id(plugin)
    except (ImproperlyConfigured, BKBaseResourceMappingError) as err:
        logger.warning(
            "[LogFlowStorageInvalidBinding] CollectorConfigID => %s; CollectorPluginID => %s; Reason => %s",
            collector.collector_config_id,
            collector.collector_plugin_id,
            err,
        )
        return None


def build_storage_sql(
    collector: CollectorConfig,
    table_id: Optional[str],
    now: Optional[datetime.datetime] = None,
) -> Optional[str]:
    """拼 Doris 水位 SQL；结果表 ID 非法时返回 None（由调用方置 query_ok=0）。

    Doris 与 Hive 的日期函数格式符不同: （``%Y%m%d`` vs ``yyyyMMdd``）
    配置为 N 时窗口为「今天 - (N-1) 天」到今天（含两端，共 N 个分区日）。
    必须同时限定上界：未来分区若存在脏数据，只有下界时会被 MAX 取到。
    必须带 ``collector_config_id`` 过滤：多个采集项可能写同一张插件结果表，
    否则整表最新会掩盖单采集项异常。
    """
    table_id = (table_id or "").strip()
    if not table_id or not _TABLE_ID_PATTERN.match(table_id):
        return None
    # 容器常为 UTC，而 BKBase 的 thedate 分区日按项目时区（Asia/Shanghai）生成；
    # 用本地时间算窗口两端，避免凌晨 0~8 点少算一天。now 为测试注入：naive 视为本地时间，aware 则换算。
    today = now or datetime.datetime.now(tz=timezone.get_current_timezone())
    if today.tzinfo is not None:
        today = today.astimezone(timezone.get_current_timezone())
    lookback_days = max(settings.LOG_FLOW_STORAGE_LOOKBACK_DAYS - 1, 0)
    start_date = (today - datetime.timedelta(days=lookback_days)).strftime("%Y%m%d")
    end_date = today.strftime("%Y%m%d")
    return (
        f"SELECT max(bk_receive_time) AS m FROM {table_id} "
        f"WHERE collector_config_id = {int(collector.collector_config_id)} "
        f"AND thedate >= {int(start_date)} "
        f"AND thedate <= {int(end_date)}"
    )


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
    """存储端：首轮只查 Doris 的 ``max(bk_receive_time)``。

    返回 ``{"query_ok": 0|1, "has_watermark": 0|1, "receive_time": int|None}``。
    ``query_ok`` 只表示查询结果：查询成功但无水位时保留 1，缺失水位/延迟留空。
    ``timeout`` 为本轮剩余时间预算，与固定上限取较小值。
    """
    if storage_type not in STORAGE_TYPES:
        logger.warning("[LogFlowStorageUnsupported] StorageType => %s", storage_type)
        return {"query_ok": 0, "has_watermark": 0, "receive_time": None}
    if timeout is not None and timeout <= 0:
        return {"query_ok": 0, "has_watermark": 0, "receive_time": None}

    table_id = get_result_table_id(collector)
    sql = build_storage_sql(collector, table_id)
    if sql is None:
        logger.warning(
            "[LogFlowStorageInvalidTable] CollectorConfigID => %s; CollectorPluginID => %s; TableID => %s",
            collector.collector_config_id,
            collector.collector_plugin_id,
            table_id,
        )
        return {"query_ok": 0, "has_watermark": 0, "receive_time": None}

    query_timeout = float(settings.LOG_FLOW_STORAGE_QUERY_TIMEOUT)
    if timeout is not None:
        query_timeout = min(query_timeout, max(float(timeout), 0.001))
    try:
        resp = api.bk_base.query_sync(
            sql=sql,
            prefer_storage=storage_type,
            request_timeout=query_timeout,
        )
    except Exception:  # NOCC:broad-except(单采集项失败不能中断整轮)
        logger.exception(
            "[LogFlowStorageFailed] CollectorConfigID => %s; StorageType => %s",
            collector.collector_config_id,
            storage_type,
        )
        return {"query_ok": 0, "has_watermark": 0, "receive_time": None}

    # query_sync 的响应形如 {"list": [{"m": ...}]}
    rows = (resp or {}).get("list") or []
    receive_time = _to_seconds(rows[0].get("m")) if rows and isinstance(rows[0], dict) else None
    if receive_time is None or receive_time <= 0:
        # 查询成功但窗口内无有效水位（含 max 返回 0/负值）：保留成功状态，不编延迟。
        # 若把 0 当水位，lag 会变成「源端时间戳 - 0」的数十年级假告警。
        return {"query_ok": 1, "has_watermark": 0, "receive_time": None}
    return {"query_ok": 1, "has_watermark": 1, "receive_time": receive_time}
