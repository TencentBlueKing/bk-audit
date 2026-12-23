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
from typing import Iterable, List, Optional

from bk_resource import resource

from apps.notice.constants import (
    ROLE_OPERATOR,
    ROLE_OPERATOR_LEADER,
    ROLE_SCENE_ADMIN,
    ROLE_SCENE_USER,
    ROLE_SYSTEM_ADMIN,
)
from apps.notice.models import NoticeGroup
from services.web.risk.models import Risk


def build_group_snapshot(group: NoticeGroup) -> dict:
    """固化单个用户组配置（模板不进快照，发送时取最新）。"""
    return {
        "group_id": group.group_id,
        "group_name": group.group_name,
        "members": list(group.group_member or []),
        "channels": list(group.notice_config or []),
        "wecom_groups": list(getattr(group, "wecom_groups", None) or []),
    }


def build_target_snapshot(
    processor: Optional[Iterable[NoticeGroup]] = None,
    follower: Optional[Iterable[NoticeGroup]] = None,
    confirmer: Optional[Iterable[NoticeGroup]] = None,
    escalation: Optional[Iterable[NoticeGroup]] = None,
) -> dict:
    """按角色固化用户组引用快照；无快照发送时回退风险字段。"""
    return {
        role: [build_group_snapshot(group) for group in (groups or [])]
        for role, groups in (
            ("processor", processor),
            ("follower", follower),
            ("confirmer", confirmer),
            ("escalation", escalation),
        )
    }


def _role_members(role: str, risk: Risk, operators: List[str]) -> List[str]:
    """根据角色 token 展开为用户名列表；无法展开返回空，避免误发。"""
    if role in (ROLE_OPERATOR, ROLE_OPERATOR_LEADER):
        return list(operators)
    try:
        if role == ROLE_SCENE_ADMIN:
            return list(resource.scene.get_scene_admin(scene_id=risk.scene_id) or [])
        if role == ROLE_SCENE_USER:
            return list(resource.scene.get_scene_user(scene_id=risk.scene_id) or [])
        if role == ROLE_SYSTEM_ADMIN:
            return list(resource.user_manage.get_system_admin() or [])
    except Exception:  # NOCC:broad-except(角色展开失败不阻断发送，仅跳过该角色)
        return []
    return []


def resolve_recipients(
    groups_snapshot: List[dict],
    risk: Optional[Risk] = None,
    operators: Optional[List[str]] = None,
) -> List[str]:
    """
    从组快照解析最终接收人：字符串成员原样保留，role 成员展开，按用户 ID 去重。
    """
    operators = operators or (list(risk.current_operator or []) if risk else [])
    recipients: List[str] = []
    seen = set()
    for snapshot in groups_snapshot or []:
        for member in snapshot.get("members") or []:
            value = member.get("value") if isinstance(member, dict) else member
            member_type = member.get("type") if isinstance(member, dict) else "user"
            if member_type == "role":
                resolved = _role_members(value, risk, operators) if risk else []
                if value == ROLE_OPERATOR or value == ROLE_OPERATOR_LEADER:
                    resolved = list(operators)
            else:
                resolved = [value] if value else []
            for item in resolved:
                if item and item not in seen:
                    seen.add(item)
                    recipients.append(item)
    return recipients


def dedupe_primary_over_follower(primary: List[str], follower: List[str]) -> List[str]:
    """同人同渠道处理人优先于关注人：返回去重后的处理人列表 + 非重复关注人。"""
    seen = set(primary)
    return list(primary) + [user for user in follower if user not in seen]


def resolve_from_snapshot_or_legacy(
    risk: Risk,
    role: str,
    operators: Optional[List[str]] = None,
) -> List[str]:
    """
    有 notice_target_snapshot 时按角色解析；无快照时回退旧字段。
    """
    snapshot = risk.notice_target_snapshot or {}
    if snapshot.get(role):
        return resolve_recipients(snapshot[role], risk=risk, operators=operators)

    # 存量回退
    operators = operators or list(risk.current_operator or [])
    if role == "follower":
        legacy = risk.notice_group_snapshot or []
        if legacy:
            return resolve_recipients(
                [{"members": item.get("group_member", [])} for item in legacy], risk=risk, operators=operators
            )
        return list(risk.notice_users or [])
    if role in ("processor", "confirmer"):
        return list(getattr(risk, role, None) or [])
    if role == "escalation":
        return []
    return []


def get_groups_by_ids(group_ids: Iterable[int]) -> List[NoticeGroup]:
    ids = [gid for gid in group_ids if gid is not None]
    if not ids:
        return []
    return list(NoticeGroup.objects.filter(group_id__in=ids))


def _personal_channels(groups_snapshot: List[dict]) -> List[str]:
    """汇总组快照中的个人渠道（rtx/mail/sms/voice），去重保序。"""
    channels: List[str] = []
    for snapshot in groups_snapshot or []:
        for item in snapshot.get("channels") or []:
            channel = item.get("msg_type") if isinstance(item, dict) else item
            # wecom_group 不写入 notice_config，由 wecom_groups 单独展开
            if channel and channel not in channels:
                channels.append(channel)
    return channels


def build_notice_batches(
    risk: Risk,
    role: str,
    operators: Optional[List[str]] = None,
    scene_id: Optional[int] = None,
) -> List[dict]:
    """
    按快照/回退字段展开通知批次：个人渠道批次 + 企业微信群批次。
    """
    snapshot = risk.notice_target_snapshot or {}
    groups_snapshot = snapshot.get(role) or []
    operators = operators or list(risk.current_operator or [])

    batches: List[dict] = []

    # 个人渠道：按 groups_snapshot 的 channels 展开；无快照回退默认 mail
    recipients = resolve_from_snapshot_or_legacy(risk, role, operators=operators)
    personal_channels = _personal_channels(groups_snapshot) or ["mail"]
    if recipients:
        for channel in personal_channels:
            batches.append(
                {
                    "channel": channel,
                    "batch_key": f"{role}:{channel}",
                    "receivers": list(recipients),
                    "original_receivers": [{"type": "user", "value": r} for r in recipients],
                }
            )

    # 企业微信群：展开组快照里的 wecom_groups，带 group_id 供失败回写
    group_targets: List[dict] = []
    seen_chat = set()
    for snapshot_item in groups_snapshot:
        group_id = snapshot_item.get("group_id")
        for item in snapshot_item.get("wecom_groups") or []:
            if not isinstance(item, dict):
                continue
            chat_id = item.get("chat_id")
            if not chat_id or chat_id in seen_chat:
                continue
            seen_chat.add(chat_id)
            group_targets.append(
                {
                    "chat_id": chat_id,
                    "bot_key": item.get("bot_key") or "",
                    "group_id": group_id,
                }
            )
    if group_targets:
        batches.append(
            {
                "channel": "wecom_group",
                "batch_key": f"{role}:wecom_group",
                "receivers": group_targets,
                "original_receivers": group_targets,
            }
        )

    return batches
