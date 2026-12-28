"""风险事件查询使用毫秒半开窗口，分区按项目本地日期计算。"""
from __future__ import annotations

import re
from datetime import datetime
from typing import TYPE_CHECKING

from django.utils import timezone
from django.utils.translation import gettext
from rest_framework import serializers

from core.utils.time import mstimestamp_to_date_string
from services.web.query.utils.time_range import parse_log_time

if TYPE_CHECKING:
    from services.web.risk.models import Risk


def risk_event_bounds(risk: Risk) -> tuple[int, int]:
    """列表 JOIN 使用风险资产的秒级时间列。只在这里扩展末秒，避免展示时间向上取整后再次扩窗。"""
    end = risk.event_end_time or timezone.now()
    return int(risk.event_time.timestamp()) * 1000, (int(end.timestamp()) + 1) * 1000


def event_query_bounds(
    start_time: str, end_time: str, include_end_time: bool | str, risk: Risk | None
) -> tuple[int, int]:
    """将请求和风险资产的交集统一为毫秒区间 [start, stop)，start >= stop 表示空集。"""
    try:
        start = parse_log_time(start_time)
        end = parse_log_time(end_time)
    except (ValueError, TypeError, OverflowError) as exc:
        raise serializers.ValidationError(gettext("时间格式不合法。")) from exc

    start_ms = int(start.timestamp() * 1000)
    stop_ms = int(end.timestamp() * 1000)
    inclusive = serializers.BooleanField().run_validation(include_end_time)
    if start > end:
        return start_ms, start_ms
    if inclusive:
        # 只传到秒时包含整个末秒。显式 .000 仍要求精确到毫秒，解析后的 microsecond 无法区分。
        precise = end.microsecond != 0 or re.search(r"\d{2}:?\d{2}:?\d{2}[.,]\d+", end_time)
        stop_ms += 1 if precise else 1000

    if risk is None:
        return start_ms, stop_ms
    risk_start, risk_stop = risk_event_bounds(risk)
    return max(start_ms, risk_start), min(stop_ms, risk_stop)


def format_event_time(event: dict) -> str:
    """详情与工单均优先展示查询窗口使用的落库时间。"""
    timestamp = event.get("dtEventTimeStamp")
    if timestamp is None:
        timestamp = event.get("event_time")
    try:
        return mstimestamp_to_date_string(int(timestamp))
    except (ValueError, TypeError, OSError, OverflowError):
        return ""


def event_partition_dates(start_ms: int, end_ms: int) -> tuple[str, str]:
    """参数为实际可能命中的首、末毫秒，包含两端。"""
    zone = timezone.get_default_timezone()
    return (
        datetime.fromtimestamp(start_ms / 1000, zone).strftime("%Y%m%d"),
        datetime.fromtimestamp(end_ms / 1000, zone).strftime("%Y%m%d"),
    )
