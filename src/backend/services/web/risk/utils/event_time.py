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
from services.web.risk.constants import RiskStatus

if TYPE_CHECKING:
    from services.web.risk.models import Risk


def event_millis(value: datetime) -> int:
    return int(value.timestamp()) * 1000 + value.microsecond // 1000


def window_end(first: datetime, last: datetime | None, status: str, upper: datetime) -> datetime:
    """缺末次时间时与列表反查一致，关单不延展到同键新风险。"""
    if last is not None:
        return last
    return first if status == RiskStatus.CLOSED else upper


def risk_event_bounds(risk: Risk) -> tuple[int, int]:
    """主库命中时间精确到毫秒。仅资产表缺少毫秒列时，列表 JOIN 才回退到秒。"""
    end = window_end(risk.event_time, risk.event_end_time, risk.status, timezone.now())
    return event_millis(risk.event_time), event_millis(end) + 1


def inclusive_event_end(end: datetime, raw_end: str) -> datetime:
    """请求只传到秒时包含整个末秒。显式 .000 解析后也为整秒，需从原文识别。"""
    if end.microsecond or re.search(r"\d{2}:?\d{2}:?\d{2}[.,]\d+", raw_end):
        return end
    return end.replace(microsecond=999999)


def event_query_bounds(
    start_time: str, end_time: str, include_end_time: bool | str, risk: Risk | None
) -> tuple[int, int]:
    """将请求和风险资产的交集统一为毫秒区间 [start, stop)，start >= stop 表示空集。"""
    try:
        start = parse_log_time(start_time)
        end = parse_log_time(end_time)
    except (ValueError, TypeError, OverflowError) as exc:
        raise serializers.ValidationError(gettext("时间格式不合法。")) from exc

    start_ms = event_millis(start)
    inclusive = serializers.BooleanField().run_validation(include_end_time)
    # 同一末秒内，起点可带毫秒，须先还原含上界的实际终点再判断空区间。
    if inclusive:
        end = inclusive_event_end(end, end_time)
    if start > end:
        return start_ms, start_ms
    stop_ms = event_millis(end) + (1 if inclusive else 0)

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
