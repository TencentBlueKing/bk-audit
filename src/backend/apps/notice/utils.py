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
import hashlib
from collections import defaultdict
from typing import Any, Dict, List, Optional

from django.core.exceptions import ValidationError

from apps.notice.constants import (
    ROLE_OPERATOR,
    ROLE_OPERATOR_LEADER,
    ConvergeStatus,
    EventType,
    MemberType,
    MemberVariable,
    NoticeChannel,
)


def build_dedup_key(*parts: object) -> str:
    """按字段长度前缀拼接业务键并计算 SHA-256，避免分隔符歧义。"""
    normalized = ["" if part is None else str(part) for part in parts]
    payload = "".join(f"{len(value)}:{value}" for value in normalized)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def validate_new_chain_notice_log(
    *,
    event_type: str,
    msg_type: list,
    converge_status: str = ConvergeStatus.NORMAL.value,
) -> None:
    """校验新链路 NoticeLogV2 行关键字段，禁止写入旧扫描器可误识别的数据。"""
    if event_type not in EventType.values:
        raise ValidationError({"event_type": "event_type 必须为 6 类业务事件之一"})
    if not isinstance(msg_type, list) or len(msg_type) != 1:
        raise ValidationError({"msg_type": "msg_type 必须为单元素数组 [channel]"})
    if msg_type[0] not in NoticeChannel.values:
        raise ValidationError({"msg_type": "channel 必须为 NoticeChannel 合法渠道"})
    if converge_status not in ConvergeStatus.values:
        raise ValidationError({"converge_status": "converge_status 必须为 normal/held/summary"})


def normalize_group_member(member: object) -> dict:
    """将旧字符串成员和新 typed 成员统一为 {type, value}。"""
    if isinstance(member, dict):
        member_type = member.get("type")
        value = member.get("value")
        if member_type not in MemberType.values:
            raise ValidationError({"group_member": "成员类型不合法"})
        if not isinstance(value, str) or not value.strip():
            raise ValidationError({"group_member": "成员值不能为空"})
        return {"type": member_type, "value": value.strip()}
    if isinstance(member, str):
        value = member.strip()
        if not value:
            raise ValidationError({"group_member": "成员值不能为空"})
        if value == MemberVariable.OPERATOR.value:
            return {"type": MemberType.ROLE.value, "value": ROLE_OPERATOR}
        if value == MemberVariable.OPERATOR_LEADER.value:
            return {"type": MemberType.ROLE.value, "value": ROLE_OPERATOR_LEADER}
        return {"type": MemberType.USER.value, "value": value}
    raise ValidationError({"group_member": "成员结构不合法"})


def normalize_group_members(members: object) -> list:
    if not isinstance(members, list):
        raise ValidationError({"group_member": "group_member 必须为列表"})
    return [normalize_group_member(member) for member in members]


def is_email_only_group(group_member: object) -> bool:
    """
    通知组是否仅含邮箱成员（无内部用户/角色）。

    这类组只能用于通知，不可被风险处理人、关注人、确认人等人员字段引用。
    """
    try:
        members = normalize_group_members(group_member)
    except ValidationError:
        return False
    return bool(members) and all(member["type"] == MemberType.EMAIL.value for member in members)


def resolve_wecom_bot_key(value: str = "") -> str:
    """获取企业微信群机器人 Key：优先请求值，否则使用环境变量配置的官方 Key。"""
    from django.conf import settings

    bot_key = str(value or "").strip()
    if bot_key:
        return bot_key
    return str(getattr(settings, "OFFICIAL_WECOM_BOT_KEY", "") or "").strip()


def is_official_bot_key(value: str = "") -> bool:
    """判断机器人 Key 是否为官方默认 Key（用于回显给前端标识「使用官方默认机器人」）。"""
    from django.conf import settings

    official = str(getattr(settings, "OFFICIAL_WECOM_BOT_KEY", "") or "").strip()
    if not official:
        return False
    bot_key = str(value or "").strip()
    return bool(bot_key) and bot_key == official


# 审计事件脱敏字段；bot_key 已改为明文存储，不再列入脱敏（回显/审计均按原文）。
SENSITIVE_KEYS = frozenset({"webhook_key", "password", "token"})
MASK_VALUE = "******"


def mask_sensitive_data(value):
    """递归脱敏通知请求/响应中的敏感字段，返回新对象，不修改原始数据。"""
    if isinstance(value, dict):
        masked = {}
        for key, item in value.items():
            if isinstance(key, str) and key.lower() in SENSITIVE_KEYS and item not in (None, ""):
                masked[key] = MASK_VALUE
            else:
                masked[key] = mask_sensitive_data(item)
        return masked
    if isinstance(value, list):
        return [mask_sensitive_data(item) for item in value]
    if isinstance(value, tuple):
        return tuple(mask_sensitive_data(item) for item in value)
    return value


def _collect_group_strategy_refs(group_ids: set, rows, json_field_count: int) -> Dict[int, set]:
    """按行把 JSON 数组字段中的 group_id 归集到 strategy_id 集合。

    rows 为 (strategy_id, *json_array_fields) 的可迭代；json_field_count 为 JSON 数组字段个数。
    返回 {group_id: set(strategy_id)}，仅归集 group_ids 中关注的组
    """
    refs = defaultdict(set)
    for row in rows:
        strategy_id = row[0]
        for index in range(1, json_field_count + 1):
            values = row[index] if index < len(row) else None
            if not values:
                continue
            for gid in values:
                if gid in group_ids:
                    refs[gid].add(strategy_id)
    return refs


def _escalation_group_id(config: Any) -> Optional[int]:
    """从时限配置提取启用升级的用户组 ID，未启用或无效返回 None。

    口径与 services/web/risk/deadline.py::_resolve_escalation 一致：
    escalation.enabled 为真且 user_group_id 为正整数才算生效的升级组。
    """
    escalation = config.get("escalation") if isinstance(config, dict) else None
    if not isinstance(escalation, dict) or not escalation.get("enabled"):
        return None
    group_id = escalation.get("user_group_id")
    if group_id is None or isinstance(group_id, bool):
        return None
    try:
        parsed = int(group_id)
    except (TypeError, ValueError):
        return None
    return parsed if parsed > 0 else None


def _collect_escalation_group_refs(group_ids: set, rows) -> Dict[int, set]:
    """按行把「启用升级且引用关注组」的策略归集。

    rows 为 (strategy_id, deadline_config) 的可迭代；返回 {group_id: set(strategy_id)}。
    """
    refs = defaultdict(set)
    for strategy_id, config in rows:
        gid = _escalation_group_id(config)
        if gid is not None and gid in group_ids:
            refs[gid].add(strategy_id)
    return refs


def get_group_references_map(group_ids) -> Dict[int, List[Dict[str, Any]]]:
    """批量查询一批用户组各自被策略规则/分派规则/策略引用的策略清单

    引用口径与删除保护共用，覆盖策略规则/分派规则的人员字段、策略主字段，
    以及两者时限配置中启用的升级组（deadline_config.escalation.user_group_id）。
    """
    from services.web.strategy_v2.models import DispatchRule, Strategy, StrategyRule

    group_ids = {int(gid) for gid in group_ids}
    if not group_ids:
        return {}

    refs: Dict[int, set] = defaultdict(set)

    strategy_rule_rows = (
        StrategyRule.objects.filter(is_deleted=False).order_by().values_list("strategy_id", "processor", "follower")
    )
    for gid, sids in _collect_group_strategy_refs(group_ids, strategy_rule_rows, 2).items():
        refs[gid].update(sids)

    dispatch_rule_rows = (
        DispatchRule.objects.filter(is_deleted=False)
        .order_by()
        .values_list("strategy_id", "processor", "follower", "confirmer")
    )
    for gid, sids in _collect_group_strategy_refs(group_ids, dispatch_rule_rows, 3).items():
        refs[gid].update(sids)

    strategy_rows = (
        Strategy.objects.filter(is_deleted=False)
        .order_by()
        .values_list("strategy_id", "processor_groups", "notice_groups")
    )
    for gid, sids in _collect_group_strategy_refs(group_ids, strategy_rows, 2).items():
        refs[gid].update(sids)

    # 升级组只存在于时限配置 JSON 内，人员字段扫描不到，需按 enabled 的 escalation 单独归集
    for model in (StrategyRule, DispatchRule):
        deadline_rows = model.objects.filter(is_deleted=False).order_by().values_list("strategy_id", "deadline_config")
        for gid, sids in _collect_escalation_group_refs(group_ids, deadline_rows).items():
            refs[gid].update(sids)

    # 收集所有被引用的 strategy_id，一次查策略名
    all_strategy_ids = set().union(*refs.values()) if refs else set()
    strategy_name_map = {
        strategy.strategy_id: strategy.strategy_name
        for strategy in Strategy.objects.filter(strategy_id__in=all_strategy_ids).only("strategy_id", "strategy_name")
    }

    result = {}
    for gid, sids in refs.items():
        result[gid] = [
            {
                "resource_type": "strategy",
                "resource_id": strategy_id,
                "resource_name": strategy_name_map.get(strategy_id, ""),
            }
            for strategy_id in sids
        ]
    return result


def get_group_references(group_id: int) -> List[Dict[str, Any]]:
    """
    查询用户组被策略规则/分派规则/策略引用的策略清单

    仅返回引用来源的策略类型与策略名称（同策略去重），供列表/详情展示引用；
    引用数按同策略去重后的策略条数计算。
    """
    return get_group_references_map([group_id]).get(group_id, [])


def get_scene_referenced_strategies(scene_id: Optional[int] = None) -> List[Dict[str, Any]]:
    """
    查询「引用了通知组」的策略清单，供通知组列表按引用策略筛选的下拉候选。

    口径：
    - 传 scene_id：候选 = 绑定到该场景的策略 ∩ 至少引用一个通知组的策略。
      Strategy 保存时序列化器已强制「策略引用的通知组必须属于策略所在场景」
      （services/web/strategy_v2/serializers.py::_validate_notice_groups），
      所以候选里的策略必然引用了同场景下的通知组，用其 strategy_id 回筛
      本场景通知组一定非空，无需再对通知组做二次场景交集。
    - 不传 scene_id：平台管理视角，返回全部引用了通知组的策略（跨场景），
      与 ListNoticeGroup 不传 scene_id 时展示全部通知组保持一致。

    返回 [{"id": strategy_id, "name": strategy_name}]，按策略 ID 升序去重。
    """
    from services.web.scene.constants import ResourceVisibilityType
    from services.web.scene.filters import SceneScopeFilter
    from services.web.strategy_v2.models import DispatchRule, Strategy, StrategyRule

    strategy_ids_in_scene: Optional[set] = None
    if scene_id is not None:
        # ResourceBindingScene.resource_id 存的是 str，转 int 与 JSON 中的引用 ID 一致比较
        strategy_ids_in_scene = {
            int(sid)
            for sid in SceneScopeFilter.get_bound_resource_ids(
                scene_id=scene_id, resource_type=ResourceVisibilityType.STRATEGY
            )
        }
        if not strategy_ids_in_scene:
            return []

    # 场景内策略集合下推到每张引用表，避免全表扫描；显式 is_deleted=False 让软删过滤意图清晰。
    def _scope(queryset):
        queryset = queryset.filter(is_deleted=False)
        if strategy_ids_in_scene is not None:
            queryset = queryset.filter(strategy_id__in=strategy_ids_in_scene)
        return queryset.order_by()

    referenced: set = set()

    def _scan(rows, json_field_count: int) -> None:
        for row in rows:
            strategy_id = row[0]
            for index in range(1, json_field_count + 1):
                if row[index]:
                    referenced.add(strategy_id)
                    break

    _scan(_scope(StrategyRule.objects).values_list("strategy_id", "processor", "follower"), 2)
    _scan(_scope(DispatchRule.objects).values_list("strategy_id", "processor", "follower", "confirmer"), 3)
    _scan(_scope(Strategy.objects).values_list("strategy_id", "processor_groups", "notice_groups"), 2)
    # 升级组引用与删除保护口径保持一致：仅启用升级且组 ID 有效才算引用
    for model in (StrategyRule, DispatchRule):
        for strategy_id, config in _scope(model.objects).values_list("strategy_id", "deadline_config"):
            if _escalation_group_id(config) is not None:
                referenced.add(strategy_id)

    if not referenced:
        return []

    return [
        {"id": strategy.strategy_id, "name": strategy.strategy_name}
        for strategy in Strategy.objects.filter(strategy_id__in=referenced)
        .only("strategy_id", "strategy_name")
        .order_by("strategy_id")
    ]


def validate_wecom_group_unique(wecom_groups: List[Dict]) -> None:
    """校验同一用户组内 (bot_key, chat_id) 组合不重复；跨用户组允许相同群。"""
    from django.utils.translation import gettext

    existing = set()
    for item in wecom_groups or []:
        if not isinstance(item, dict):
            continue
        key = (item.get("bot_key"), item.get("chat_id"))
        if key in existing:
            raise ValueError(gettext("同一用户组内机器人 Key 与群会话 ID 的组合不能重复"))
        existing.add(key)
