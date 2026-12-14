# -*- coding: utf-8 -*-
"""
调用方资源权限判定的统一入口。

当前支持：
- risk：当携带 caller_resource_type=risk 与 caller_resource_id 时，校验用户是否有风险查看权限；
  通过则允许跳过原有工具/报表权限校验。

后续如有新增类型，请按策略注册方式扩展。
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping as _Mapping
from contextlib import suppress
from datetime import datetime, timedelta
from enum import Enum
from functools import singledispatch
from typing import Any, Dict, List, Optional, Tuple, Type

from bk_resource import resource
from blueapps.utils.logger import logger

from apps.permission.handlers.actions import ActionEnum
from apps.permission.handlers.resource_types import ResourceEnum
from core.exceptions import PermissionException, ValidationError
from services.web.common.constants import CallerResourceType
from services.web.scene.constants import ResourceVisibilityType, SceneStatus
from services.web.scene.filters import CompositeScopeFilter
from services.web.scene.models import Scene
from services.web.tool.models import Tool


class BaseCallerPermission:
    """调用方资源权限判定策略抽象类"""

    def has_permission(self, instance_id: str, username: str, **kwargs) -> bool:  # pragma: no cover - 简单封装
        raise NotImplementedError


class RiskCallerPermission(BaseCallerPermission):
    def has_permission(self, instance_id: str, username: str, **kwargs) -> bool:
        from services.web.risk.permissions import RiskViewPermission

        current_type = kwargs.get("current_type")
        current_object_id = kwargs.get("current_object_id")
        # 1) 先校验风险查看权限（失败会抛出权限异常，成功继续）
        perm = RiskViewPermission(actions=[ActionEnum.LIST_RISK], resource_meta=ResourceEnum.RISK)
        perm.has_risk_permission(instance_id, username)
        # 2) 基于 current_type+current_object_id/extra_context 做关系校验
        # 缺少关联对象即拒绝：仅凭 caller 上下文无法确定实际访问目标，
        # 放行等于允许调用方跳过原有工具/策略权限校验
        if not current_type or not current_object_id:
            logger.warning(
                "[drill_perm_diag] missing drill context: risk=%s current_type=%s current_object_id=%s",
                instance_id,
                current_type,
                current_object_id,
            )
            raise PermissionException(f'使用{CallerResourceType.RISK.value}:{instance_id}', '?')
        valid = self.extra_context_validate(current_type, current_object_id, instance_id, kwargs)
        if not valid:
            # 下钻权限校验失败诊断日志（保留用于排障定位）
            logger.warning(
                "[drill_perm_diag] extra_context_validate failed: risk=%s current_type=%s current_object_id=%s",
                instance_id,
                current_type,
                current_object_id,
            )
        return valid

    def extra_context_validate(self, current_type, current_object_id, instance_id, kwargs):
        # 如果存在current_type但current_type异常则检验不通过
        try:
            ct = CurrentType(current_type)
        except ValueError:
            raise ValidationError("下钻上下文类型非法")
        if ct == CurrentType.STRATEGY:
            return is_risk_related_to_strategy(instance_id, current_object_id)
        if ct == CurrentType.TOOL:
            # 工具与风险「非关联 / 变量不匹配」属于业务性不可用，非越权：
            # 直接抛 ValidationError（400），绕开 should_skip_permission 的统一 403 包装
            if not is_tool_related_to_risk(instance_id, current_object_id):
                raise ValidationError("该工具与当前风险无关联，无法下钻")
            # 如调用方传入了工具变量值，则基于策略字段 drill_config 与风险事件进行值校验
            tool_variable_items = kwargs.get("tool_variables") or []
            variable_values = {item["raw_name"]: item["value"] for item in tool_variable_items}
            drill_field = kwargs.get("drill_field")
            event_start_time = kwargs.get("event_start_time")
            event_end_time = kwargs.get("event_end_time")
            if variable_values:
                valid = validate_tool_variables_with_risk(
                    risk_id=instance_id,
                    tool_uid=current_object_id,
                    variable_values=variable_values,
                    drill_field=drill_field,
                    start_time=event_start_time,
                    end_time=event_end_time,
                )
                if not valid:
                    # 下钻权限校验失败诊断日志（保留用于排障定位）
                    logger.warning(
                        "[drill_perm_diag] tool variables invalid: risk=%s tool=%s drill_field=%s "
                        "start=%s end=%s vars=%s",
                        instance_id,
                        current_object_id,
                        drill_field,
                        event_start_time,
                        event_end_time,
                        list(variable_values.keys()),
                    )
                    raise ValidationError("下钻参数与当前风险不匹配，无法下钻")
            return True


# 权限处理器注册表：resource_type -> 权限处理器
# 受支持的调用者资源类型


CALLER_RESOURCE_TYPE_CHOICES = tuple((i.value, i.value) for i in CallerResourceType)

_CALLER_PERMISSIONS: Dict[str, Type[BaseCallerPermission]] = {
    CallerResourceType.RISK.value: RiskCallerPermission,
}


class CurrentType(str, Enum):
    """当前对象类型（用于调用方上下文关联判断）"""

    STRATEGY = "strategy"
    TOOL = "tool"


CURRENT_TYPE_CHOICES = tuple((i.value, i.value) for i in CurrentType)


def should_skip_permission(
    caller_resource_type: Optional[str],
    caller_resource_id: Optional[str],
    username: str,
    raise_exception: bool = True,
    **kwargs,
) -> bool:
    """
    依据调用方资源上下文判断是否跳过原有权限校验。

    返回：
      - True：已验证调用方资源权限，通过，允许跳过后续原有权限校验；
      - False：未命中或不支持该类型，走原有权限校验。
    """

    if not caller_resource_type or not caller_resource_id:
        return False

    rtype = str(caller_resource_type).lower()
    permission_handler = _CALLER_PERMISSIONS.get(rtype)
    if permission_handler and permission_handler().has_permission(caller_resource_id, username, **kwargs):
        return True
    elif raise_exception:
        raise PermissionException(f'使用{caller_resource_type}:{caller_resource_id}', '?')
    else:
        return False


def extract_caller_context(source: Any) -> Tuple[Optional[str], Optional[str]]:
    """从 dict 或 request 中提取 caller_resource_type 与 caller_resource_id

    对 request 源只读取请求体：调用方上下文属于安全判定输入，
    允许 query 参数覆盖会让鉴权层与执行层读到不同的一份数据。
    """
    if isinstance(source, _Mapping):
        return source.get("caller_resource_type"), source.get("caller_resource_id")
    crt = None
    cri = None
    with suppress(Exception):
        data = getattr(source, "data", None) or {}
        crt = data.get("caller_resource_type")
        cri = data.get("caller_resource_id")
    return crt, cri


def extract_extra_variables(source: Any) -> Dict[str, Any]:
    """
    从 dict 或 request 中提取额外上下文参数，形成动态 kwargs。
    当前支持：
      - current_type：如 "strategy" / "tool"
      - current_object_id：如策略ID/工具UID
      - tool_variable：当 current_type=tool 且调用方传入了执行变量时，提取变量名->值映射
      - event_start_time：当 current_type=tool 且调用方传入了执行变量时，提取事件开始时间
      - event_end_time：当 current_type=tool 且调用方传入了执行变量时，提取事件结束时间
      - drill_field：当 current_type=tool 时，指定应使用的字段 drill_config

    对 request 源只读取请求体，与 extract_caller_context 保持同一数据源。
    """
    extra: Dict[str, Any] = {}

    def _collect(mapping: _Mapping):
        for variable in (
            "current_type",
            "current_object_id",
            "event_start_time",
            "event_end_time",
            "drill_field",
            "tool_variables",
        ):
            extra[variable] = mapping.get(variable)

    if isinstance(source, _Mapping):
        _collect(source)
    else:
        with suppress(Exception):
            _collect(getattr(source, "data", None) or {})
    return extra


def is_tool_related_to_risk(risk_id: str, tool_uid: str) -> bool:
    """
    校验指定风险的策略是否关联给定工具，并确保风险所属场景启用且工具在该场景可见。
    （工具广场展示开关不参与下钻权限判定）

    返回 True 表示存在关联且可访问，False 表示不存在或无法定位。
    """
    from services.web.risk.models import Risk
    from services.web.strategy_v2.models import StrategyTool

    risk = Risk.objects.filter(risk_id=risk_id).only("strategy_id", "scene_id").first()
    if not risk or not risk.strategy_id:
        # 下钻权限校验失败诊断日志（保留用于排障定位）
        logger.warning("[drill_perm_diag] risk missing or no strategy: risk=%s tool=%s", risk_id, tool_uid)
        return False

    if not StrategyTool.objects.filter(strategy_id=risk.strategy_id, tool_uid=tool_uid).exists():
        logger.warning(
            "[drill_perm_diag] strategy not linked to tool: risk=%s strategy=%s tool=%s",
            risk_id,
            risk.strategy_id,
            tool_uid,
        )
        return False

    scene_id = risk.scene_id
    if not scene_id:
        logger.warning("[drill_perm_diag] risk has no scene: risk=%s tool=%s", risk_id, tool_uid)
        return False

    if not Scene.objects.filter(scene_id=scene_id, status=SceneStatus.ENABLED).exists():
        logger.warning("[drill_perm_diag] scene not enabled: risk=%s scene=%s tool=%s", risk_id, scene_id, tool_uid)
        return False

    tool = CompositeScopeFilter.filter_queryset(
        queryset=Tool.all_latest_tools().filter(uid=tool_uid),
        scene_id=[scene_id],
        system_id=[],
        resource_type=ResourceVisibilityType.TOOL,
        pk_field="uid",
    ).first()
    if not tool:
        logger.warning(
            "[drill_perm_diag] tool not visible in scene: risk=%s scene=%s tool=%s", risk_id, scene_id, tool_uid
        )
        return False

    # 工具广场展示开关（status）仅控制广场展示，不影响下钻：不再校验是否已发布
    return True


@singledispatch
def collection_to_tuple(collection: Any) -> Tuple[Any, ...]:
    return collection


@collection_to_tuple.register
def _dict_to_tuple(iterable: dict) -> Tuple[tuple, ...]:
    return tuple(iterable.items())


@collection_to_tuple.register
def _list_to_tuple(iterable: list) -> Tuple[str, ...]:
    return tuple(iterable)


def validate_tool_variables_with_risk(
    risk_id: str,
    tool_uid: str,
    variable_values: Dict[str, Any],
    drill_field: Optional[str] = None,
    start_time: Optional[str] = None,
    end_time: Optional[str] = None,
) -> bool:
    """
    基于策略字段 drill_config(DrillConfig) 与风险 event_data，对工具执行变量进行值校验：
      - FIXED_VALUE：变量值必须等于配置的 target_value
      - FIELD：变量值必须等于 event_data 中的 target_value (basic和非basic处理逻辑不同，详见具体逻辑)
    仅对在 mapping（由 drill_config 针对该 tool 建立的映射）中声明的变量进行校验；
    未在 mapping 中声明的变量不参与校验。
    若风险/策略不可用、字段值校验失败，返回 False。
    """
    from services.web.risk.models import Risk
    from services.web.strategy_v2.constants import StrategyFieldSourceEnum
    from services.web.tool.constants import TargetValueTypeEnum

    if not start_time or not end_time or not drill_field:
        return False

    # 不限制 .only 字段：FIELD 引用兜底需按动态字段名取风险对象任意字段
    risk = Risk.objects.filter(risk_id=risk_id).first()
    if not risk or not risk.strategy_id:
        return False

    event_record = _get_risk_event_record(risk, start_time, end_time)
    uncheck_field, mapping, has_binding = _collect_check_rules(risk, tool_uid, drill_field)
    # 溯源失败即拒绝：四份字段配置中不存在 (drill_field, tool_uid) 绑定关系，
    # 说明字段名为编造或配置已删除，携带变量值的请求不可信（正常下钻必然命中绑定）
    if not has_binding:
        logger.warning(
            "[drill_perm_diag] drill field not bound to tool: risk=%s tool=%s drill_field=%s",
            risk_id,
            tool_uid,
            drill_field,
        )
        return False

    for name, value in variable_values.items():
        if name in uncheck_field:
            continue
        rules = mapping.get(name)
        # 若变量未在 mapping 中声明，则跳过校验
        if not rules:
            continue
        # 逐个规则进行校验
        match_result = []
        for rule in rules:
            if rule["type"] == TargetValueTypeEnum.FIXED_VALUE.value:
                # 时间类变量按端比较：相对时间端不比较，固定端必须一致；其他变量整体比较
                if rule.get("is_time"):
                    matched = _time_fixed_value_matched(value, rule["target"])
                else:
                    matched = value == rule["target"]
                if not matched:
                    match_result.append(False)
                    continue
            elif rule["type"] == TargetValueTypeEnum.FIELD.value:
                # 取值来源顺序（对齐前端 bk-vision-result 取值口径 + 数据新旧原则）：
                # ① 事件顶层：当前事件 basic 字段（list_event 实时数据）
                # ② 风险对象基础字段：风险元字段（如 risk_level）为风险单权威数据、前端顶层取值来源，
                #    且不存在于事件记录中（事件扩展可能存在同名的巧合字段，语义归属风险对象故优先）
                # ③ 事件扩展数据：当前事件 event_data 字段（实时）
                # ④ 风险快照扩展字段：建单时的旧数据，最后兜底（不得抢先于当前事件扩展数据）
                # 显式声明来源时按声明裁剪：basic →（①②）；其他来源 →（③④）；
                # 未声明（配置端"单入参工具自动引用当前字段"流程不填该字段，前端空类型
                # 同样按根对象取值）：全序列依次查找
                tft = (rule.get("target_field_type") or "").lower()
                target = rule["target"]
                if tft == StrategyFieldSourceEnum.BASIC.value:
                    lookups = (
                        lambda: event_record.get(target),
                        lambda: _get_risk_basic_field_values(risk, target),
                    )
                elif tft:
                    lookups = (
                        lambda: event_record.get("event_data", {}).get(target),
                        lambda: _get_risk_snapshot_field(risk, target),
                    )
                else:
                    lookups = (
                        lambda: event_record.get(target),
                        lambda: _get_risk_basic_field_values(risk, target),
                        lambda: event_record.get("event_data", {}).get(target),
                        lambda: _get_risk_snapshot_field(risk, target),
                    )

                expected = None
                for lookup in lookups:
                    risk_value = lookup()
                    if isinstance(risk_value, set):
                        # 事件记录来源：值集合非空即命中
                        if risk_value:
                            expected = risk_value
                            break
                        continue
                    if isinstance(risk_value, datetime):
                        # 时间字段：生成常见序列化表示（epoch 毫秒/秒、常规字符串含取整、ISO8601），
                        # 兼容前端不同传值格式（均为同一时刻的不同表示，不构成校验放宽）
                        expected = {collection_to_tuple(v) for v in _datetime_value_candidates(risk_value)}
                        break
                    if risk_value is not None and risk_value != "" and risk_value != []:
                        expected = {collection_to_tuple(risk_value)}
                        break
                # 各来源均无值时按不匹配处理（正常拒绝），
                # 避免 expected=None 在后续遍历中抛 TypeError（接口 500 而非 403）
                expected = expected or set()
                value_to_match = collection_to_tuple(value)
                single_value = (
                    value_to_match[0] if (len(value_to_match) == 1 and isinstance(value_to_match, tuple)) else None
                )
                combined_expected = {','.join(str(per) for per in item) for item in expected if isinstance(item, tuple)}
                if not expected or (
                    (value_to_match not in expected)
                    and (value_to_match not in combined_expected)
                    and (single_value not in expected if single_value else True)
                ):
                    match_result.append(False)
                    continue
            match_result.append(True)
        if not any(match_result):
            return False
    return True


def _is_relative_time_item(value: Any) -> bool:
    """时间（范围）选择器的单个相对时间表达式（如 now / now-6h / now-1y / now-3M / now-93d）。

    相对表达式随当前时刻变化，属选择器的默认值声明而非固定约束：前端初始化时会将其
    展开为具体时刻传参，无法也不应与配置字符串直接比对。
    """
    return isinstance(value, str) and value.strip().lower().startswith("now")


def _is_relative_time_value(value: Any) -> bool:
    """时间范围中是否含相对时间端（任一端为相对表达式即为真）。"""
    items = value if isinstance(value, list) else [value]
    return any(_is_relative_time_item(v) for v in items)


_FIXED_TIME_FORMATS = (
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y-%m-%d",
    "%Y/%m/%d %H:%M:%S",
    "%Y/%m/%d %H:%M",
    "%Y/%m/%d",
)


def _parse_fixed_time(value: Any) -> Optional[datetime]:
    """按常见时间格式解析固定时间端，无法解析返回 None。"""
    for fmt in _FIXED_TIME_FORMATS:
        with suppress(TypeError, ValueError):
            return datetime.strptime(str(value).strip(), fmt)
    return None


def _is_same_fixed_time(expected: Any, actual: Any) -> bool:
    """时间变量固定端的等值比较：先按原值比较，写法不同时各自解析为时刻后比较。"""
    if expected == actual:
        return True
    expected_time, actual_time = _parse_fixed_time(expected), _parse_fixed_time(actual)
    return expected_time is not None and expected_time == actual_time


def _time_fixed_value_matched(value: Any, target: Any) -> bool:
    """时间类变量固定值规则的匹配：相对时间端不比较，固定端必须与传入值一致。

    - 全部为相对时间（如 ['now-1y', 'now']）：默认值声明，不做值校验
    - 含固定端（如 ['now-1y', '2026-12-31 23:59:59']）：固定端逐一比较，相对端跳过
    - 传入值与配置的端数不一致，或任一固定端不一致：不匹配
    """
    expected = target if isinstance(target, list) else [target]
    actual = value if isinstance(value, list) else [value]
    if expected and all(_is_relative_time_item(item) for item in expected):
        return True
    if len(expected) != len(actual):
        return False
    return all(
        _is_relative_time_item(item) or _is_same_fixed_time(item, passed) for item, passed in zip(expected, actual)
    )


def _collect_check_rules(risk, tool_uid: str, drill_field: Optional[str] = None):
    """生成检查规则

    返回 (uncheck_field, mapping, has_binding)：
      - has_binding：四份字段配置（风险元字段 + 三组事件字段）中是否存在
        (field_name == drill_field 且 drill_config 绑定 tool_uid) 的绑定关系；
        False 表示 drill_field 与该工具无绑定（字段名编造或配置已删除），调用方应拒绝。
    """
    from services.web.strategy_v2.models import Strategy
    from services.web.tool.constants import (
        BKVisionFieldCategory,
        FieldCategory,
        TargetValueTypeEnum,
    )
    from services.web.tool.models import Tool

    strategy = (
        Strategy.objects.filter(strategy_id=risk.strategy_id)
        .only(
            "risk_meta_field_config",
            "event_basic_field_configs",
            "event_data_field_configs",
            "event_evidence_field_configs",
        )
        .first()
    )
    if not strategy:
        return set(), {}, False

    # 某些字段类型不检查值，比如时间范围选择器常会有NOW等非具体值
    uncheck_field = set()
    # 全部时间类变量（含 BKVision 报表工具的两类）：其固定值规则按端比较
    time_fields = set()

    tool = Tool.last_version_tool(tool_uid)
    cfg = (tool.config if tool else {}) or {}
    all_time_categories = {
        FieldCategory.TIME_RANGE_SELECT,
        FieldCategory.TIME_SELECT,
        BKVisionFieldCategory.TIME_RANGER,
        BKVisionFieldCategory.TIME_PICKER,
    }
    for item in cfg.get("input_variable") or []:
        name = (item or {}).get("raw_name")
        ftype = (item or {}).get("field_category")
        if ftype in all_time_categories:
            time_fields.add(name)
        # 数据查询类工具的时间（范围）选择器变量按原设计整体豁免值校验
        if ftype in [FieldCategory.TIME_RANGE_SELECT, FieldCategory.TIME_SELECT]:
            uncheck_field.add(name)
    # BKVision 工具的时间变量不做整体豁免：固定值规则按端比较——相对时间端为默认值声明
    # 不比较，固定端（含混合范围的固定端）与字段引用规则照常校验

    # 收集所有字段的 drill_config 中与 tool_uid 匹配的映射（source_field -> (type, target, source_field_type)）
    # 遍历范围含四份字段配置：风险详情字段（risk_meta）+ 三组事件字段；
    # 同名字段多处绑定同一工具时规则合并（值校验任一匹配即通过）：
    # 两个下钻入口的前置防线一致（入口非权限边界），合并后的合法值仍全部来自策略配置
    def iter_field_configs() -> list[dict]:
        cfgs = []
        for key in (
            "risk_meta_field_config",
            "event_basic_field_configs",
            "event_data_field_configs",
            "event_evidence_field_configs",
        ):
            fields = getattr(strategy, key) or []
            if drill_field:
                fields = [f for f in fields if (f or {}).get("field_name") == drill_field]
            cfgs.extend(fields)
        return cfgs

    mapping: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    has_binding = False
    for field_cfg in iter_field_configs():
        drill_list = (field_cfg or {}).get("drill_config") or []
        for drill in drill_list:
            tool = (drill or {}).get("tool") or {}
            if not tool or tool.get("uid") != tool_uid:
                continue
            has_binding = True
            for item in drill.get("config") or []:
                src = item.get("source_field")
                tv_type = item.get("target_value_type")
                target_value = item.get("target_value")
                target_field_type = item.get("target_field_type")
                if not src or not tv_type:
                    continue
                if tv_type == TargetValueTypeEnum.FIELD.value and not target_value:
                    # 字段引用未选择目标字段（配置端可保存的残缺映射）：视为未配置值约束，
                    # 不参与校验（与"绑定工具无变量映射"的放行语义一致），避免空目标字段
                    # 取值落空导致该变量任意值均被拒绝
                    logger.warning(
                        "[drill_perm_diag] skip incomplete field mapping: risk=%s tool=%s source_field=%s",
                        risk.risk_id,
                        tool_uid,
                        src,
                    )
                    continue
                mapping[src].append(
                    {
                        "type": tv_type,
                        "target": target_value,
                        "target_field_type": target_field_type,
                        # 时间类变量的固定值规则按端比较（见 _time_fixed_value_matched）：
                        # 相对时间端视为默认值声明不比较，固定端必须一致
                        "is_time": src in time_fields,
                    }
                )
    # 返回顺序需与调用方保持一致：(uncheck_field, mapping, has_binding)
    return uncheck_field, mapping, has_binding


# 风险详情前端对这三个字段按"策略配置优先、风险单值兜底"取数（多规则策略时命中规则的
# 等级会覆盖策略级写入风险单，两层值不同），期望集合需一并覆盖两层取数路径
_STRATEGY_FALLBACK_FIELDS = ("risk_level", "risk_hazard", "risk_guidance")


def _get_risk_basic_field_values(risk, field_name: str) -> set:
    """风险对象基础字段层的期望值集合（风险元字段：风险单权威数据、前端顶层取值来源）。

    - 一般字段：Risk 模型直接列 / 关联字段（risk_tags、strategy_name）的单值
    - risk_level / risk_hazard / risk_guidance：额外并入策略配置值——前端风险详情对
      这三个字段按"策略配置优先、风险单值兜底"取数，页面实际传值可能取任一层；
      两层均为服务端权威数据（策略配置值由策略配置者设定），一并纳入不构成校验放宽
    - 时间字段：生成常见序列化表示候选（epoch 毫秒/秒、常规字符串含取整、ISO8601）
    """
    values = set()
    direct = None
    if field_name == "risk_tags":
        with suppress(Exception):
            direct = risk.get_tag_names()
    elif field_name == "strategy_name":
        if risk.strategy_id:
            with suppress(Exception):
                direct = risk.strategy.strategy_name
    else:
        direct = getattr(risk, field_name, None)
    if isinstance(direct, datetime):
        values.update(collection_to_tuple(v) for v in _datetime_value_candidates(direct))
    elif direct is not None and direct != "" and direct != []:
        values.add(collection_to_tuple(direct))
    if field_name in _STRATEGY_FALLBACK_FIELDS and risk.strategy_id:
        # 策略配置值（前端策略级优先取数路径的值域来源）
        strategy_value = None
        with suppress(Exception):
            strategy_value = getattr(risk.strategy, field_name, None)
        if strategy_value is not None and strategy_value != "" and strategy_value != []:
            values.add(collection_to_tuple(strategy_value))
    return values


def _get_risk_snapshot_field(risk, field_name: str) -> Any:
    """风险快照扩展字段（取值序列的最后兜底）。

    快照为建单时的旧数据，其中扩展字段（真实存储为单层平铺，兼容双层构造的
    event_data 嵌套键）不得抢先于当前事件扩展数据（_get_risk_event_record 亦为
    事件优先、快照兜底）。
    """
    snapshot = risk.event_data if isinstance(risk.event_data, dict) else {}
    inner = snapshot.get("event_data")
    if isinstance(inner, dict) and field_name in inner:
        return inner[field_name]
    return snapshot.get(field_name)


def _datetime_value_candidates(value: datetime) -> set:
    """时间字段引用兜底：生成常见序列化表示，兼容前端不同传值格式。

    RiskMetaFields 中时间字段声明的 time_format 为 epoch_millis；
    同时补充秒级时间戳、常规字符串、ISO8601 以兼容不同序列化口径
    （均为同一时刻的不同表示，不构成校验放宽）。
    字符串表示需转本地时区：USE_TZ=True 下模型字段为 UTC aware datetime，
    而前端序列化输出为本地时区（Asia/Shanghai），直接格式化会差 8 小时。
    最后发现时间（event_end_time）另需对齐详情序列化的取整规则：
    存在微秒时向上取整到下一秒（RiskInfoSerializer.get_event_end_time）。
    """
    from django.utils import timezone as dj_timezone

    timestamp = value.timestamp()
    local_value = dj_timezone.localtime(value) if dj_timezone.is_aware(value) else value
    ceil_value = local_value
    if local_value.microsecond > 0:
        ceil_value = local_value.replace(microsecond=0) + timedelta(seconds=1)
    return {
        str(int(timestamp * 1000)),
        str(int(timestamp)),
        local_value.strftime("%Y-%m-%d %H:%M:%S"),
        ceil_value.strftime("%Y-%m-%d %H:%M:%S"),
        local_value.isoformat(),
    }


def _get_risk_event_record(risk, start_time, end_time) -> Dict[str, Any]:
    """获取风险事件记录"""
    risk_id = risk.risk_id
    # 获取事件数据：通过接口按时间范围获取
    event_record: Dict[str, Any] = defaultdict(set, **{"event_data": defaultdict(set)})
    events = []
    try:
        events = resource.risk.list_event(
            start_time=start_time, end_time=end_time, risk_id=risk_id, page=1, page_size=100
        ).get("results", [])
    except Exception as e:
        logger.exception("Failed to get event data", exc_info=e)
    if not events:
        events = [risk.event_data]
    for event in events:
        for k, v in event.pop("event_data", {}).items():
            event_record["event_data"][k].add(collection_to_tuple(v))
        for k, v in event.items():
            event_record[k].add(collection_to_tuple(v))
    return event_record


def is_risk_related_to_strategy(risk_id: str, strategy_id: Any) -> bool:
    """
    校验指定风险是否归属于给定策略。
    - True：归属；False：不归属或无法定位
    """
    from services.web.risk.models import Risk

    try:
        sid = int(strategy_id)
    except ValueError:
        return False
    return Risk.objects.filter(risk_id=risk_id, strategy_id=sid).exists()


def should_skip_permission_from(source: Any, username: str) -> bool:
    """
    根据调用方上下文判断是否跳过原始权限校验，使用上下文权限进行判断。
    """
    crt, cri = extract_caller_context(source)
    extras = extract_extra_variables(source)
    return should_skip_permission(crt, cri, username, **extras)


def assert_caller_context_permission(source: Any, username: str, target_desc: str) -> None:
    """资源层二次校验：请求携带调用方上下文时，必须校验通过才允许继续执行。

    未携带上下文时由视图层的原有权限（UseToolPermission 等）把关，此处不拦截，
    避免打断合法的直接执行；携带上下文却未通过校验则拒绝，防止视图层被绕过。
    """
    crt, cri = extract_caller_context(source)
    if not crt or not cri:
        return
    if not should_skip_permission_from(source, username):
        raise PermissionException(f'使用{target_desc}', '?')
