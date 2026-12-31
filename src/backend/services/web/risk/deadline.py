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
# 数值来源类型：fixed 用 value 固定值；field 用 token 指向事件字段（与策略条件字段同源）
VALUE_TYPE_FIXED = "fixed"
VALUE_TYPE_FIELD = "field"
VALID_VALUE_TYPES = (VALUE_TYPE_FIXED, VALUE_TYPE_FIELD)

# 时限启用时，空/非数字/非正整数或事件字段取不到一律回退默认值：
# 完成时限 7 天；催单每 1 天一次、最多 7 次；升级启用时默认到期后 14 天。
DEFAULT_DURATION = {"value": 7, "unit": "day"}
DEFAULT_REMINDER = {"interval": 1, "unit": "day", "max_count": 7}
DEFAULT_ESCALATION_DELAY = {"value": 14, "unit": "day"}


def _parse_positive_int(value: Any) -> Optional[int]:
    """解析正整数：空/非数字/非正整数（含 bool）均返回 None。"""
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed > 0 else None


def _normalize_unit(unit: Any) -> Optional[str]:
    """解析时间单位：支持 hour/day 及中文别名（小时/天）。"""
    if isinstance(unit, str):
        unit = unit.strip()
    aliases = {"小时": "hour", "时": "hour", "h": "hour", "天": "day", "日": "day", "d": "day"}
    unit = aliases.get(unit, unit) if isinstance(unit, str) else unit
    return unit if unit in VALID_DEADLINE_UNITS else None


def _event_field_value(token: Any, context: Optional[Dict[str, Any]]) -> Any:
    """
    按事件字段名取值：复用 EventNamespace（与策略条件字段同源，优先事件顶层字段，其次 event_data 子字典）。

    token 为事件字段名（如 "deadline_days"），可选 "event.xxx" 前缀；取不到返回 None。
    """
    if not isinstance(token, str) or not context:
        return None
    name = token.strip()
    if name.startswith("event."):
        name = name[len("event.") :]
    if not name:
        return None
    event_ns = context.get("event")
    if event_ns is not None:
        try:
            # 真实上下文为 EventNamespace（属性取值）；同时兼容普通 dict
            raw = event_ns.get(name, "") if isinstance(event_ns, dict) else getattr(event_ns, name)
            value = str(raw).strip()
            return value or None
        except Exception as err:  # NOCC:broad-except(事件字段取值失败回退默认值，不阻断建单)
            logger.warning("[Deadline] resolve event field failed: token=%s error=%s", token, err)
            return None
    # 无 event 命名空间（如已固化的扁平上下文）时，回退从扁平字段/event_data 取
    data = context.get("event_data")
    if isinstance(data, dict) and name in data:
        value = str(data[name]).strip()
        return value or None
    if name in context:
        value = str(context[name]).strip()
        return value or None
    return None


def _resolve_numeric_item(
    item: Any,
    number_key: str,
    context: Optional[Dict[str, Any]],
    default_value: int,
) -> int:
    """
    解析单个数值项（duration.value / reminder.interval / reminder.max_count / escalation.delay）。

    - item 为 dict 且 value_type=field：按 token 取事件字段；
    - 否则（fixed 或直接数字）：取 item[number_key]（或 item 本身）；
    - 解析结果为空/非数字/非正整数时回退 default_value（全局默认）。
    """
    if isinstance(item, dict):
        value_type = item.get("value_type") or VALUE_TYPE_FIXED
        if value_type == VALUE_TYPE_FIELD:
            raw = _event_field_value(item.get("token"), context)
        else:
            raw = item.get(number_key)
    else:
        raw = item
    parsed = _parse_positive_int(raw)
    return parsed if parsed is not None else default_value


def _parse_duration(
    raw: Any,
    default: Dict[str, Any],
    context: Optional[Dict[str, Any]] = None,
    number_key: str = "value",
) -> Dict[str, Any]:
    """
    解析时限类配置；数值项按 value_type/token/fallback 解析，单位无效或数值均无效时回退默认值。
    """
    raw = raw if isinstance(raw, dict) else {}
    unit = _normalize_unit(raw.get("unit"))
    if unit is None:
        return dict(default)
    value = _resolve_numeric_item(raw, number_key, context, default["value"])
    return {"value": value, "unit": unit}


def _resolve_duration(config: Dict[str, Any], context: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """解析有效时限，返回 {"value": int, "unit": "hour|day"}；无效时使用默认值 7 天。"""
    return _parse_duration((config or {}).get("duration"), DEFAULT_DURATION, context, "value")


def _resolve_reminder(config: Dict[str, Any], context: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """解析催单配置；无效时默认每 1 天一次、最多 7 次。"""
    reminder = (config or {}).get("reminder")
    if not isinstance(reminder, dict):
        reminder = {}
    parsed = _parse_duration(
        reminder,
        {"value": DEFAULT_REMINDER["interval"], "unit": DEFAULT_REMINDER["unit"]},
        context,
        "interval",
    )
    unlimited = bool(reminder.get("unlimited"))
    if unlimited:
        max_count = None
    else:
        max_count = _resolve_numeric_item(reminder.get("max_count"), "value", context, DEFAULT_REMINDER["max_count"])
    return {"interval": parsed["value"], "unit": parsed["unit"], "max_count": max_count}


def _resolve_escalation(config: Dict[str, Any], context: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """
    解析升级配置；升级启用时延迟无效回退默认 14 天（升级组本身无效时不启用）。

    返回 {"enabled": bool, "delay": int, "unit": str, "user_group_id": int|None}。
    """
    escalation = (config or {}).get("escalation")
    if not isinstance(escalation, dict) or not escalation.get("enabled"):
        return {}
    unit = _normalize_unit(escalation.get("unit"))
    if unit is None:
        delay, unit = DEFAULT_ESCALATION_DELAY["value"], DEFAULT_ESCALATION_DELAY["unit"]
    else:
        delay = _resolve_numeric_item(escalation, "delay", context, DEFAULT_ESCALATION_DELAY["value"])
    group_id = _parse_positive_int(escalation.get("user_group_id"))
    return {"enabled": True, "delay": delay, "unit": unit, "user_group_id": group_id}


def build_deadline_context(risk: Risk) -> Dict[str, Any]:
    """建单时限字段引用解析上下文：与 BKSEC 渲染口径一致（含 event 命名空间与扁平字段）。"""
    try:
        from services.web.risk.bksec.render import build_render_context

        return build_render_context(risk=risk)
    except Exception as err:  # NOCC:broad-except(上下文构建失败时回退默认值，不阻断建单)
        logger.warning("[Deadline] build context failed, risk_id=%s error=%s", getattr(risk, "risk_id", ""), err)
        return {}


def _freeze_numeric_item(
    raw: Dict[str, Any],
    number_key: str,
    context: Optional[Dict[str, Any]],
    default_value: int,
) -> Dict[str, Any]:
    """把 value_type=field 的数值项固化为等效 fixed 值并写回数字键，保留原始 token 供回溯。"""
    updated = dict(raw)
    updated["value_type"] = VALUE_TYPE_FIXED
    updated[number_key] = _resolve_numeric_item(raw, number_key, context, default_value)
    return updated


def render_deadline_config(config: Dict[str, Any], context: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """
    建单时固化字段引用：把 value_type=field 的项解析为等效 fixed 值并写回对应数字键，
    同时保留原始 token 供回溯。固化后 config_snapshot 不再依赖事件上下文，
    重开/启动计时直接读已固化值。
    """
    rendered = dict(config or {})
    if not context:
        return rendered
    for section, number_key, default_value in (
        ("duration", "value", DEFAULT_DURATION["value"]),
        ("reminder", "interval", DEFAULT_REMINDER["interval"]),
        ("escalation", "delay", DEFAULT_ESCALATION_DELAY["value"]),
    ):
        raw = rendered.get(section)
        if isinstance(raw, dict) and raw.get("value_type") == VALUE_TYPE_FIELD:
            rendered[section] = _freeze_numeric_item(raw, number_key, context, default_value)
    # reminder.max_count 为独立数值项（可选 dict 形式），同样固化其字段引用
    reminder = rendered.get("reminder")
    if isinstance(reminder, dict):
        max_count = reminder.get("max_count")
        if isinstance(max_count, dict) and max_count.get("value_type") == VALUE_TYPE_FIELD:
            updated_reminder = dict(reminder)
            updated_reminder["max_count"] = _freeze_numeric_item(
                max_count, "value", context, DEFAULT_REMINDER["max_count"]
            )
            rendered["reminder"] = updated_reminder
    return rendered


def resolve_deadline_config(config: Dict[str, Any], risk: Optional[Risk] = None) -> Dict[str, Any]:
    """
    解析时限配置最终有效值（建单时调用）：先按事件上下文固化字段引用，再解析有效值。

    返回 {"enabled", "duration", "reminder", "escalation"}；未启用返回空 dict。
    """
    if not (config or {}).get("enabled"):
        return {}
    context = build_deadline_context(risk) if risk is not None else None
    rendered = render_deadline_config(config, context)
    return {
        "enabled": True,
        "duration": _resolve_duration(rendered, context),
        "reminder": _resolve_reminder(rendered, context),
        "escalation": _resolve_escalation(rendered, context),
    }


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
        # 按天计算归一到业务时区的 10:00：start 常为 UTC（timezone.now()），
        # 直接 replace(hour=10) 会保留 UTC 时区导致偏离业务时区，需先转本地时区再按本地日历加天并设为 10:00。
        local = start.astimezone(timezone.get_default_timezone()) if timezone.is_aware(start) else start
        result = local + datetime.timedelta(days=value)
        return result.replace(hour=10, minute=0, second=0, microsecond=0)
    return start + datetime.timedelta(hours=value)


@transaction.atomic
def create_deadline_instance(
    risk: Risk,
    config: Dict[str, Any],
    strategy_id: int,
    matched_rule_id: Optional[int] = None,
) -> Optional[RiskDeadlineInstance]:
    """建风险时创建时限实例；时限未启用也写占位（status=pending, cycle_no=1）。

    启用时先按风险事件上下文固化 value_type=field 的事件字段引用，
    解析后为空/非数字/非正整数均回退默认值：完成时限 7 天；催单每 1 天最多 7 次；升级启用时 14 天。
    config_snapshot 保存固化后的配置（含原始 token），便于回溯且重开不依赖事件上下文。
    """
    enabled = bool((config or {}).get("enabled"))
    rendered_config = render_deadline_config(config, build_deadline_context(risk)) if enabled else dict(config or {})
    resolved_config = resolve_deadline_config(config, risk)
    resolved = resolved_config.get("duration") or {}
    reminder = resolved_config.get("reminder") or {}
    escalation = resolved_config.get("escalation") or {}
    instance, _ = RiskDeadlineInstance.objects.get_or_create(
        risk_id=risk.risk_id,
        cycle_no=1,
        defaults={
            "strategy_id": strategy_id,
            "matched_rule_id": matched_rule_id,
            "config_snapshot": rendered_config,
            "resolved_duration": resolved,
            "reminder_interval": reminder,
            "reminder_max_count": reminder.get("max_count"),
            "escalation_user_group_id": escalation.get("user_group_id"),
            "status": DeadlineStatus.PENDING.value,
        },
    )
    return instance


@transaction.atomic
def start_deadline(risk: Risk, started_at: Optional[datetime.datetime] = None) -> None:
    """进入待处理开始计时。

    只对「最新周期」生效：先按 cycle_no 锁定最新周期再判断是否 PENDING，
    避免关单只停 ACTIVE 而遗留历史 PENDING 周期时，重开后再转单误启动旧周期，
    导致新旧两套催单/升级同时生效。最新周期已 ACTIVE 时幂等跳过（转单不重置计时），
    已 STOPPED 或不存在时不启动；重开创建的新周期（PENDING）从此刻开始计时。
    """
    instance = (
        RiskDeadlineInstance.objects.select_for_update().filter(risk_id=risk.risk_id).order_by("-cycle_no").first()
    )
    if instance is None or instance.status != DeadlineStatus.PENDING.value:
        return
    started_at = started_at or timezone.now()
    duration = _parse_duration(instance.resolved_duration, DEFAULT_DURATION)
    due_at = _add_interval(started_at, duration["value"], duration["unit"])
    reminder = instance.reminder_interval if isinstance(instance.reminder_interval, dict) else {}
    update_fields = ["deadline_started_at", "due_at", "status"]
    instance.deadline_started_at = started_at
    instance.due_at = due_at
    instance.status = DeadlineStatus.ACTIVE.value
    if reminder.get("interval") is not None:
        instance.next_reminder_at = _add_interval(due_at, reminder["interval"], reminder.get("unit", "day"))
        update_fields.append("next_reminder_at")
    if instance.escalation_user_group_id:
        escalation = _resolve_escalation(instance.config_snapshot or {})
        if escalation.get("enabled"):
            delay = escalation["delay"]
            if escalation["unit"] == "hour":
                base = due_at + datetime.timedelta(hours=delay)
            else:
                base = due_at + datetime.timedelta(days=delay)
            instance.escalation_at = _next_workday_10am(base)
            update_fields.append("escalation_at")
    instance.save(update_fields=update_fields)


@transaction.atomic
def stop_deadline(risk_id: str, cycle_no: Optional[int] = None) -> None:
    """关单/误报/白名单/自动关单必须停计时。

    同时终止计时中（ACTIVE）与未启动（PENDING）的周期：只停 ACTIVE 会遗留历史
    PENDING 周期，重开后再进待处理可能被误启动，出现多周期并存计时。
    """
    queryset = RiskDeadlineInstance.objects.filter(
        status__in=[DeadlineStatus.ACTIVE.value, DeadlineStatus.PENDING.value]
    )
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
    resolved_config = resolve_deadline_config(base, risk)
    resolved = resolved_config.get("duration") or {}
    reminder = resolved_config.get("reminder") or {}
    escalation = resolved_config.get("escalation") or {}
    return RiskDeadlineInstance.objects.create(
        risk_id=risk.risk_id,
        cycle_no=new_cycle_no,
        strategy_id=getattr(risk, "strategy_id", 0) or 0,
        matched_rule_id=getattr(risk, "strategy_rule_id", None),
        config_snapshot=base or {},
        resolved_duration=resolved,
        reminder_interval=reminder,
        reminder_max_count=reminder.get("max_count"),
        escalation_user_group_id=escalation.get("user_group_id"),
        status=DeadlineStatus.PENDING.value,
    )


def get_current_cycle_no(risk_id: str) -> int:
    instance = RiskDeadlineInstance.objects.filter(risk_id=risk_id).order_by("-cycle_no").first()
    return instance.cycle_no if instance else 1


def due_instances():
    """返回需要处理的活跃时限实例。"""
    return RiskDeadlineInstance.objects.filter(status=DeadlineStatus.ACTIVE.value)
