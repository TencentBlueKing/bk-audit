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
from typing import Any, Dict, List

from django.core.exceptions import ValidationError
from django.db.models import Q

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


BOT_KEY_PREFIX = "enc:"


def resolve_wecom_bot_key(value: str = "") -> str:
    """获取企业微信群机器人 Key：优先请求值，否则使用环境变量配置的官方 Key。"""
    from django.conf import settings

    bot_key = str(value or "").strip()
    if bot_key:
        return bot_key
    return str(getattr(settings, "OFFICIAL_WECOM_BOT_KEY", "") or "").strip()


def encrypt_bot_key(value: str) -> str:
    if not value:
        return ""
    if value.startswith(BOT_KEY_PREFIX):
        return value
    from apps.bk_crypto.crypto import asymmetric_cipher

    return f"{BOT_KEY_PREFIX}{asymmetric_cipher.encrypt(value)}"


def decrypt_bot_key(value: str) -> str:
    if not value or not isinstance(value, str) or not value.startswith(BOT_KEY_PREFIX):
        return value or ""
    from apps.bk_crypto.crypto import asymmetric_cipher

    try:
        return asymmetric_cipher.decrypt(value[len(BOT_KEY_PREFIX) :])
    except Exception:
        return ""


SENSITIVE_KEYS = frozenset({"bot_key", "webhook_key", "password", "token"})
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


def get_group_references(group_id: int) -> List[Dict[str, Any]]:
    """
    查询用户组被策略规则/分派规则/策略引用的策略清单。

    仅返回引用来源的策略类型与策略名称（同策略去重），供列表/详情展示引用；
    引用数按同策略去重后的策略条数计算。
    """
    from services.web.strategy_v2.models import DispatchRule, Strategy, StrategyRule

    seen = {}
    strategy_ids = set()

    rule_q = Q(processor__contains=group_id) | Q(follower__contains=group_id)
    strategy_ids.update(
        StrategyRule.objects.filter(is_deleted=False).filter(rule_q).values_list("strategy_id", flat=True)
    )

    dispatch_q = Q(processor__contains=group_id) | Q(follower__contains=group_id) | Q(confirmer__contains=group_id)
    strategy_ids.update(
        DispatchRule.objects.filter(is_deleted=False).filter(dispatch_q).values_list("strategy_id", flat=True)
    )

    strategy_q = Q(processor_groups__contains=group_id) | Q(notice_groups__contains=group_id)
    strategy_ids.update(
        Strategy.objects.filter(is_deleted=False).filter(strategy_q).values_list("strategy_id", flat=True)
    )

    for strategy in Strategy.objects.filter(strategy_id__in=strategy_ids).only("strategy_id", "strategy_name"):
        seen[strategy.strategy_id] = {
            "resource_type": "strategy",
            "resource_id": strategy.strategy_id,
            "resource_name": strategy.strategy_name,
        }
    return list(seen.values())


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
