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
from typing import Dict, Iterable, List, Optional, Tuple

from bk_resource import resource
from blueapps.utils.logger import logger

from apps.meta.constants import SYSTEM_ADMIN_KEY
from apps.meta.models import GlobalMetaConfig
from apps.notice.constants import (
    ROLE_OPERATOR,
    ROLE_OPERATOR_LEADER,
    ROLE_SCENE_ADMIN,
    ROLE_SCENE_USER,
    ROLE_SYSTEM_ADMIN,
    MemberType,
    NoticeChannel,
)
from apps.notice.feature import is_external_email_enabled, is_wecom_group_enabled
from apps.notice.models import NoticeGroup
from apps.notice.utils import normalize_group_member
from services.web.risk.models import Risk

EMAIL_MEMBER_TYPE = MemberType.EMAIL.value
EMAIL_CHANNELS = {NoticeChannel.MAIL.value}

# 用户组快照形态：
# {group_id, group_name, members:[{type,value}], channels:[...], wecom_groups:[...]}
# 写：建单时按风险上下文将 role 成员展开为 user 成员固化，发送期不再现查；
# 读：保留 user/email 类型，按渠道过滤（邮箱仅支持邮件）。


def _get_scene_role_members(scene_id: Optional[int], field: str) -> List[str]:
    """按场景字段（managers/users）取场景角色成员。"""
    if not scene_id:
        return []
    from services.web.scene.models import Scene

    scene = Scene.objects.filter(scene_id=scene_id).first()
    if not scene:
        return []
    return [member for member in (getattr(scene, field, None) or []) if member]


def _role_members(role: str, risk: Optional[Risk], operators: List[str]) -> List[str]:
    """根据角色 token 展开为用户名列表；无法展开返回空，避免误发。"""
    if role == ROLE_OPERATOR:
        return list(operators)
    if role == ROLE_OPERATOR_LEADER:
        result: List[str] = []
        for operator in operators:
            try:
                leader = resource.user_manage.retrieve_leader(id=operator)
            except Exception as err:  # NOCC:broad-except(单个责任人查上级失败不阻断其他成员)
                logger.warning("[NoticeTarget] retrieve leader failed operator=%s err=%s", operator, err)
                leader = ""
            if leader:
                result.append(leader)
        return result
    if risk is None:
        return []
    if role == ROLE_SCENE_ADMIN:
        return _get_scene_role_members(risk.scene_id, "managers")
    if role == ROLE_SCENE_USER:
        return _get_scene_role_members(risk.scene_id, "users")
    if role == ROLE_SYSTEM_ADMIN:
        # 系统管理员取全局配置（与 apps.meta.utils.tools.is_system_admin 同源）
        return [user for user in (GlobalMetaConfig.get(config_key=SYSTEM_ADMIN_KEY, default=[]) or []) if user]
    return []


def _typed_members(
    members: Iterable[object],
    risk: Optional[Risk] = None,
    operators: Optional[List[str]] = None,
) -> List[Dict[str, str]]:
    """组成员按风险上下文展开为 typed 成员（role 展开为 user，其余类型保留）。"""
    operator_list = list(operators) if operators is not None else list((risk.current_operator if risk else None) or [])
    return _normalize_snapshot_members(members, risk=risk, operators=operator_list)


def _expand_members(
    members: Iterable[object],
    risk: Risk,
    operators: List[str],
) -> List[Dict[str, str]]:
    """将组成员解析为 typed 成员：role 成员按风险上下文展开为 user 成员，其余类型保留。"""
    return _normalize_snapshot_members(members, risk=risk, operators=operators)


def _normalize_snapshot_members(
    members: Iterable[object],
    risk: Optional[Risk] = None,
    operators: Optional[List[str]] = None,
) -> List[Dict[str, str]]:
    """
    快照成员归一为 typed 列表（字符串兼容为 user）。

    建单固化的快照不含 role 成员；存量未固化快照中的 role 成员在此按传入 operators 兜底展开。
    """
    operator_list = list(operators) if operators is not None else list((risk.current_operator if risk else None) or [])
    result: List[Dict[str, str]] = []
    seen = set()
    for raw in members or []:
        try:
            member = normalize_group_member(raw)
        except Exception:  # NOCC:broad-except(非法成员跳过，避免阻断通知)
            continue
        if member["type"] == MemberType.ROLE.value:
            resolved = _role_members(member["value"], risk, operator_list)
            for item in resolved:
                key = (MemberType.USER.value, item)
                if item and key not in seen:
                    seen.add(key)
                    result.append({"type": MemberType.USER.value, "value": item})
            continue
        key = (member["type"], member["value"])
        if key in seen:
            continue
        seen.add(key)
        result.append(member)
    return result


def build_group_snapshot(
    group: NoticeGroup,
    risk: Optional[Risk] = None,
    operators: Optional[List[str]] = None,
) -> dict:
    """
    固化单个用户组配置（模板不进快照，发送时取最新）。

    角色成员在建单时展开为 user 成员固化；未传 risk 时保留原成员（兼容旧调用）。
    """
    raw_members = list(group.group_member or [])
    if risk is not None:
        members = _expand_members(raw_members, risk, list(operators) if operators is not None else [])
    else:
        members = raw_members
    return {
        "group_id": group.group_id,
        "group_name": group.group_name,
        "members": members,
        "channels": list(group.notice_config or []),
        "wecom_groups": list(getattr(group, "wecom_groups", None) or []),
    }


def build_target_snapshot(
    processor: Optional[Iterable[NoticeGroup]] = None,
    follower: Optional[Iterable[NoticeGroup]] = None,
    confirmer: Optional[Iterable[NoticeGroup]] = None,
    escalation: Optional[Iterable[NoticeGroup]] = None,
    risk: Optional[Risk] = None,
    operators: Optional[List[str]] = None,
) -> dict:
    """
    按角色固化用户组快照；角色成员按风险上下文展开为 user 成员。
    """
    operator_list = list(operators) if operators is not None else list((risk.current_operator if risk else None) or [])
    return {
        role: [build_group_snapshot(group, risk=risk, operators=operator_list) for group in (groups or [])]
        for role, groups in (
            ("processor", processor),
            ("follower", follower),
            ("confirmer", confirmer),
            ("escalation", escalation),
        )
    }


def _recomputed_groups(
    groups_snapshot: List[dict],
    risk: Optional[Risk],
    operators: List[str],
) -> List[dict]:
    """
    按最新处理人重算快照成员：仅对仍含 role 成员的快照组生效，保留 email 等非角色成员。

    用于两处：
    - 同步处理器快照（sync_processor_snapshot）；
    - 兼容存量快照中未展开的 role 成员（发送期兜底）。
    """
    recomputed: List[dict] = []
    for snapshot in groups_snapshot or []:
        raw_members = snapshot.get("members") or []
        has_role = False
        for item in raw_members:
            if isinstance(item, dict) and item.get("type") == MemberType.ROLE.value:
                has_role = True
                break
        if not has_role:
            recomputed.append(dict(snapshot))
            continue
        if risk is None or not operators:
            recomputed.append(dict(snapshot))
            continue
        expanded = _expand_members(raw_members, risk, operators)
        # 保留原始非角色成员（如 email）
        seen = {(item["type"], item["value"]) for item in expanded}
        for item in raw_members:
            if isinstance(item, dict) and item.get("type") == MemberType.ROLE.value:
                continue
            try:
                member = normalize_group_member(item)
            except Exception:  # NOCC:broad-except(非法成员跳过)
                continue
            key = (member["type"], member["value"])
            if key not in seen:
                seen.add(key)
                expanded.append(member)
        updated = dict(snapshot)
        updated["members"] = expanded
        recomputed.append(updated)
    return recomputed


def resolve_members(
    groups_snapshot: List[dict],
    risk: Optional[Risk] = None,
    operators: Optional[List[str]] = None,
) -> List[Dict[str, str]]:
    """
    从组快照解析最终成员（保留 user/email 类型），按 (类型, 值) 去重。

    快照成员在建单时已固化为 user/email；仅存量未固化的 role 成员按传入 operators 兜底展开。
    """
    result: List[Dict[str, str]] = []
    seen = set()
    for snapshot in groups_snapshot or []:
        for member in _normalize_snapshot_members(snapshot.get("members") or [], risk=risk, operators=operators):
            key = (member["type"], member["value"])
            if key in seen:
                continue
            seen.add(key)
            result.append(member)
    return result


def resolve_recipients(
    groups_snapshot: List[dict],
    risk: Optional[Risk] = None,
    operators: Optional[List[str]] = None,
) -> List[str]:
    """从组快照解析最终接收人标识（兼容旧调用，返回 value 列表）。"""
    return [member["value"] for member in resolve_members(groups_snapshot, risk=risk, operators=operators)]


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

    # 存量回退：处理人取 current_operator（风险无 processor 字段），确认人取 confirmer
    operators = list(operators) if operators is not None else list(risk.current_operator or [])
    if role == "follower":
        legacy = risk.notice_group_snapshot or []
        if legacy:
            return resolve_recipients(
                [{"members": item.get("group_member", [])} for item in legacy], risk=risk, operators=operators
            )
        return list(risk.notice_users or [])
    if role == "processor":
        return list(operators)
    if role == "confirmer":
        return list(risk.confirmer or [])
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


def _filter_members_for_channel(
    members: List[Dict[str, str]],
    channel: str,
    external_email_enabled: bool,
) -> List[Dict[str, str]]:
    """按渠道过滤成员：邮箱成员仅支持邮件渠道，且受外部邮箱特性开关约束。"""
    if channel in EMAIL_CHANNELS and external_email_enabled:
        return list(members)
    return [member for member in members if member.get("type") != EMAIL_MEMBER_TYPE]


def _resolve_role_members_and_channels(
    risk: Risk,
    role: str,
    operators: List[str],
) -> Tuple[List[Dict[str, str]], List[str]]:
    """
    确定某角色用于构建批次的成员与个人渠道。

    优先使用快照（组快照含渠道与 wecom_groups）；无快照时回退旧字段并默认 mail 渠道。
    """
    snapshot = risk.notice_target_snapshot or {}
    groups_snapshot = snapshot.get(role) or []
    if groups_snapshot:
        members = resolve_members(groups_snapshot, risk=risk, operators=operators)
        return members, _personal_channels(groups_snapshot)

    members = [
        {"type": MemberType.USER.value, "value": recipient}
        for recipient in resolve_from_snapshot_or_legacy(risk, role, operators=operators)
        if recipient
    ]
    return members, ["mail"]


def build_notice_batches(
    risk: Risk,
    role: str,
    operators: Optional[List[str]] = None,
    scene_id: Optional[int] = None,
) -> List[dict]:
    """
    按快照/回退字段展开通知批次：个人渠道批次 + 企业微信群批次。

    - 邮箱成员仅进入 mail 批次，且受通知开关约束；
    - 企业微信群开关关闭时不生成 wecom_group 批次，避免生命周期钩子被校验异常阻断。
    """
    snapshot = risk.notice_target_snapshot or {}
    groups_snapshot = snapshot.get(role) or []
    operators = list(operators) if operators is not None else list(risk.current_operator or [])

    members, personal_channels = _resolve_role_members_and_channels(risk, role, operators)
    external_email_enabled = is_external_email_enabled()

    batches: List[dict] = []
    for channel in personal_channels:
        channel_members = _filter_members_for_channel(members, channel, external_email_enabled)
        if not channel_members:
            continue
        receivers = [member["value"] for member in channel_members]
        batches.append(
            {
                "channel": channel,
                "batch_key": f"{role}:{channel}",
                "receivers": receivers,
                "original_receivers": list(channel_members),
            }
        )

    # 企业微信群：展开组快照里的 wecom_groups，带 group_id 供失败回写
    if is_wecom_group_enabled():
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


def _processor_role_members(groups_snapshot: List[dict]) -> List[Dict[str, str]]:
    """收集组快照中的角色成员（role 类型）。"""
    role_members: List[Dict[str, str]] = []
    seen = set()
    for snapshot in groups_snapshot or []:
        for item in snapshot.get("members") or []:
            if not isinstance(item, dict) or item.get("type") != MemberType.ROLE.value:
                continue
            key = (item["type"], item.get("value"))
            if key in seen:
                continue
            seen.add(key)
            role_members.append(dict(item))
    return role_members


def _replace_role_members_in_groups(
    groups_snapshot: List[dict],
    old_role_members: List[Dict[str, str]],
    new_role_members: List[Dict[str, str]],
) -> List[dict]:
    """把快照组中的旧角色成员替换为按最新处理人重算的成员，保留其余成员顺序与去重。"""
    old_keys = {(item["type"], item.get("value")) for item in old_role_members}
    updated_groups: List[dict] = []
    for snapshot in groups_snapshot or []:
        updated = dict(snapshot)
        members: List[Dict[str, str]] = []
        seen = set()
        for item in snapshot.get("members") or []:
            if isinstance(item, dict):
                key = (item.get("type"), item.get("value"))
                if key in old_keys:
                    continue
            else:
                # 旧字符串角色成员，按 role 值替换
                try:
                    normalized = normalize_group_member(item)
                except Exception:  # NOCC:broad-except(非法成员跳过)
                    continue
                key = (normalized["type"], normalized["value"])
                if key in old_keys:
                    continue
                if key in seen:
                    continue
                seen.add(key)
                members.append(normalized)
                continue
            if key in seen:
                continue
            seen.add(key)
            members.append(dict(item))
        for item in new_role_members:
            key = (item["type"], item["value"])
            if key in seen:
                continue
            seen.add(key)
            members.append(dict(item))
        updated["members"] = members
        updated_groups.append(updated)
    return updated_groups


def sync_processor_snapshot(
    risk: Risk,
    operators: Optional[List[str]] = None,
) -> bool:
    """
    处理人变更后（转单/重开/确认/审批回退等）同步 notice_target_snapshot.processor。

    仅同步仍含角色成员的快照组：按最新处理人重算角色成员，非角色成员（如显式用户、邮箱）保留。
    无角色成员或无快照时无需同步（发送期由 current_operator 回退）。
    返回是否发生变更。
    """
    snapshot = risk.notice_target_snapshot or {}
    processor_groups = snapshot.get("processor") or []
    if not processor_groups:
        return False
    old_role_members = _processor_role_members(processor_groups)
    if not old_role_members:
        return False
    operators = list(operators) if operators is not None else list(risk.current_operator or [])
    new_role_members = _expand_members(old_role_members, risk, operators)
    updated_groups = _replace_role_members_in_groups(processor_groups, old_role_members, new_role_members)
    if updated_groups == processor_groups:
        return False
    updated_snapshot = dict(snapshot)
    updated_snapshot["processor"] = updated_groups
    risk.notice_target_snapshot = updated_snapshot
    return True


def sync_escalation_snapshot(risk: Risk, group: Optional[NoticeGroup]) -> bool:
    """
    升级组在建单后可能才确定（时限配置的 escalation.user_group_id），
    将升级用户组固化进 notice_target_snapshot.escalation。返回是否发生变更。
    """
    snapshot = risk.notice_target_snapshot or {}
    if not group:
        return False
    escalation = snapshot.get("escalation") or []
    existing_ids = {item.get("group_id") for item in escalation if isinstance(item, dict)}
    if group.group_id in existing_ids:
        return False
    escalation = list(escalation) + [build_group_snapshot(group, risk=risk)]
    updated_snapshot = dict(snapshot)
    updated_snapshot["escalation"] = escalation
    risk.notice_target_snapshot = updated_snapshot
    return True
