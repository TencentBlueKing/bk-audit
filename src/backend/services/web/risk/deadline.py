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
from typing import Any, Dict, Optional

from blueapps.utils.logger import logger
from chinese_calendar import is_workday
from django.db import transaction
from django.utils import timezone

from apps.notice.constants import DeadlineStatus
from services.web.risk.models import Risk, RiskDeadlineInstance

VALID_DEADLINE_UNITS = ("hour", "day")


def _resolve_duration(config: Dict[str, Any]) -> Dict[str, Any]:
    """解析有效时限，返回 {"value": int, "unit": "hour|day"}；配置不完整返回空 dict。"""
    duration = (config or {}).get("duration") or {}
    value = duration.get("value")
    unit = duration.get("unit")
    if value is None or unit not in VALID_DEADLINE_UNITS:
        return {}
    try:
        value = int(value)
    except (TypeError, ValueError):
        return {}
    if value <= 0:
        return {}
    return {"value": value, "unit": unit}


def _resolve_reminder(config: Dict[str, Any]) -> Dict[str, Any]:
    """解析催单配置；未配置 interval 返回空 dict（不催单）。"""
    reminder = (config or {}).get("reminder") or {}
    interval = reminder.get("interval")
    unit = reminder.get("unit")
    if interval is None or unit not in VALID_DEADLINE_UNITS:
        return {}
    try:
        interval = int(interval)
    except (TypeError, ValueError):
        return {}
    if interval <= 0:
        return {}
    unlimited = bool(reminder.get("unlimited"))
    max_count = reminder.get("max_count")
    if not unlimited:
        try:
            max_count = int(max_count)
        except (TypeError, ValueError):
            return {}
        if max_count <= 0:
            return {}
    return {"interval": interval, "unit": unit, "max_count": None if unlimited else max_count}


def _next_workday_10am(dt: datetime.datetime) -> datetime.datetime:
    """到期后顺延到下一个工作日 10:00。

    若 dt 当天 10:00 已过（hour >= 10），从次日开始找；否则从当天开始找，
    循环跳过周末/节假日，直到命中工作日，返回当日 10:00。
    """
    candidate = dt.astimezone(timezone.get_default_timezone())
    if candidate.hour >= 10:
        candidate = candidate + datetime.timedelta(days=1)
    candidate = candidate.replace(hour=10, minute=0, second=0, microsecond=0)
    while not is_workday(candidate.date()):
        candidate = candidate + datetime.timedelta(days=1)
    return candidate


def _add_interval(start: datetime.datetime, value: int, unit: str) -> datetime.datetime:
    if unit == "day":
        # 按天计算归一到 10:00
        result = start + datetime.timedelta(days=value)
        return result.replace(hour=10, minute=0, second=0, microsecond=0)
    return start + datetime.timedelta(hours=value)


@transaction.atomic
def create_deadline_instance(
    risk: Risk,
    config: Dict[str, Any],
    strategy_id: int,
    matched_rule_id: Optional[int] = None,
) -> Optional[RiskDeadlineInstance]:
    """建风险时创建时限实例；时限未启用也写占位（status=pending, cycle_no=1）。"""
    enabled = bool((config or {}).get("enabled"))
    resolved = _resolve_duration(config) if enabled else {}
    reminder = _resolve_reminder(config) if enabled else {}
    escalation = (config or {}).get("escalation") or {}
    instance, _ = RiskDeadlineInstance.objects.get_or_create(
        risk_id=risk.risk_id,
        cycle_no=1,
        defaults={
            "strategy_id": strategy_id,
            "matched_rule_id": matched_rule_id,
            "config_snapshot": config or {},
            "resolved_duration": resolved,
            "reminder_interval": reminder,
            "reminder_max_count": reminder.get("max_count"),
            "escalation_user_group_id": escalation.get("user_group_id") if escalation.get("enabled") else None,
            "status": DeadlineStatus.PENDING.value,
        },
    )
    return instance


@transaction.atomic
def start_deadline(risk: Risk, started_at: Optional[datetime.datetime] = None) -> None:
    """进入待处理开始计时。

    对当前最新周期生效：重开创建的新周期同样从 PENDING 启动；
    已 ACTIVE 的周期幂等跳过，因此转单等再次调用不会重置已有计时。
    """
    instance = (
        RiskDeadlineInstance.objects.select_for_update()
        .filter(risk_id=risk.risk_id, status=DeadlineStatus.PENDING.value)
        .order_by("-cycle_no")
        .first()
    )
    if instance is None or not instance.resolved_duration:
        return
    started_at = started_at or timezone.now()
    duration = instance.resolved_duration
    due_at = _add_interval(started_at, duration.get("value", 0), duration.get("unit", "day"))
    reminder = instance.reminder_interval or {}
    update_fields = ["deadline_started_at", "due_at", "status"]
    instance.deadline_started_at = started_at
    instance.due_at = due_at
    instance.status = DeadlineStatus.ACTIVE.value
    if reminder.get("interval") is not None:
        instance.next_reminder_at = _add_interval(due_at, reminder["interval"], reminder.get("unit", "day"))
        update_fields.append("next_reminder_at")
    if instance.escalation_user_group_id:
        escalation = (instance.config_snapshot or {}).get("escalation") or {}
        delay = escalation.get("delay")
        delay_unit = escalation.get("unit") or "day"
        try:
            delay = int(delay)
        except (TypeError, ValueError):
            delay = None
        if delay is not None and delay > 0:
            if delay_unit == "hour":
                base = due_at + datetime.timedelta(hours=delay)
            else:
                base = due_at + datetime.timedelta(days=delay)
            instance.escalation_at = _next_workday_10am(base)
            update_fields.append("escalation_at")
    instance.save(update_fields=update_fields)


@transaction.atomic
def stop_deadline(risk_id: str, cycle_no: Optional[int] = None) -> None:
    """关单/误报/白名单/自动关单必须停计时。"""
    queryset = RiskDeadlineInstance.objects.filter(status=DeadlineStatus.ACTIVE.value)
    if cycle_no is not None:
        queryset = queryset.filter(cycle_no=cycle_no)
    else:
        queryset = queryset.filter(risk_id=risk_id)
    updated = queryset.update(status=DeadlineStatus.STOPPED.value)
    if updated:
        logger.info("[DeadlineStopped] risk_id=%s cycle_no=%s count=%s", risk_id, cycle_no, updated)


@transaction.atomic
def reopen_deadline(risk: Risk, new_cycle_no: int, config: Dict[str, Any], context: Optional[Dict[str, Any]] = None):
    """重开：递增 cycle_no，重置计时/催单次数/升级状态。"""
    instance = RiskDeadlineInstance.objects.filter(risk_id=risk.risk_id).order_by("-cycle_no").first()
    base = instance.config_snapshot if instance else config
    enabled = bool((base or {}).get("enabled"))
    resolved = _resolve_duration(base) if enabled else {}
    reminder = _resolve_reminder(base) if enabled else {}
    escalation = (base or {}).get("escalation") or {}
    return RiskDeadlineInstance.objects.create(
        risk_id=risk.risk_id,
        cycle_no=new_cycle_no,
        strategy_id=getattr(risk, "strategy_id", 0) or 0,
        matched_rule_id=getattr(risk, "strategy_rule_id", None),
        config_snapshot=base or {},
        resolved_duration=resolved,
        reminder_interval=reminder,
        reminder_max_count=reminder.get("max_count"),
        escalation_user_group_id=escalation.get("user_group_id") if escalation.get("enabled") else None,
        status=DeadlineStatus.PENDING.value,
    )


def get_current_cycle_no(risk_id: str) -> int:
    instance = RiskDeadlineInstance.objects.filter(risk_id=risk_id).order_by("-cycle_no").first()
    return instance.cycle_no if instance else 1


def due_instances():
    """返回需要处理的活跃时限实例。"""
    return RiskDeadlineInstance.objects.filter(status=DeadlineStatus.ACTIVE.value)
