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
from typing import Dict, Iterable, List, Optional, Tuple, Union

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
# {group_id, group_name, members:[{type,value}], raw_members:[原始成员(含role token)],
#  channels:[...], wecom_groups:[...]}
# 写：建单时固化 user/email 成员，同时保留 raw_members 原始模板（含 role token）；
#     处理人变更（转单/重开/关闭等）后，按 raw_members + 最新处理人重建 members。
# 读：保留 user/email 类型，按渠道过滤（邮箱仅支持邮件）。
# 说明：role 成员在建单时可能因 current_operator 尚未就绪展开为空，故必须保留原始模板，
# 不能仅凭展开后的 members 判断是否需要重建。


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

    同时保留 raw_members 原始成员模板（含 role token）：角色成员在建单时可能因
    current_operator 尚未产生而展开为空，发送/流转时需按原始模板 + 最新处理人重建。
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
        "raw_members": raw_members,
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


def _snapshot_template_members(snapshot: dict) -> List[object]:
    """
    取快照组用于重算的原始成员模板。

    优先 raw_members（建单时固化的原始模板，含 role token）；存量快照无该字段时回退 members。
    """
    raw_members = snapshot.get("raw_members")
    if raw_members:
        return list(raw_members)
    return list(snapshot.get("members") or [])


def _is_role_member(raw: object) -> bool:
    """判断原始成员是否为 role 类型（兼容旧字符串写法）。"""
    try:
        return normalize_group_member(raw)["type"] == MemberType.ROLE.value
    except Exception:  # NOCC:broad-except(非法成员按非角色处理)
        return False


def _recompute_group_members(
    snapshot: dict,
    risk: Optional[Risk],
    operators: Optional[List[str]],
) -> List[Dict[str, str]]:
    """
    按原始成员模板 + 最新处理人重建快照组成员。

    - 显式 user / email 成员原样保留；
    - role 成员按传入 operators 展开（operators 为空时 role 展开为空，不误发）；
    - 无法解析的成员忽略。
    """
    template = _snapshot_template_members(snapshot)
    return _normalize_snapshot_members(template, risk=risk, operators=operators or [])


def _materialize_members(groups_snapshot: List[dict]) -> List[Dict[str, str]]:
    """把原始成员模板里的非角色成员归一并去重（用于发送期即使角色展开为空也保留显式成员）。"""
    result: List[Dict[str, str]] = []
    seen = set()
    for snapshot in groups_snapshot or []:
        for member in _normalize_snapshot_members(_snapshot_template_members(snapshot)):
            key = (member["type"], member["value"])
            if key in seen:
                continue
            seen.add(key)
            result.append(member)
    return result


def _has_role_template(snapshot: dict) -> bool:
    """快照组原始模板是否包含 role 成员（仅这类组需要随处理人重建）。"""
    for item in _snapshot_template_members(snapshot):
        if isinstance(item, dict):
            if item.get("type") == MemberType.ROLE.value:
                return True
        elif _is_role_member(item):
            return True
    return False


def _recomputed_groups(
    groups_snapshot: List[dict],
    risk: Optional[Risk],
    operators: List[str],
) -> List[dict]:
    """
    按最新处理人重算快照成员：基于 raw_members 原始模板（含 role token）重建 members，
    保留 email 等非角色成员；无原始模板时回退当前 members。

    用于：
    - 同步处理器快照（sync_processor_snapshot）；
    - 发送期按最新处理人解析（build_notice_batches）。
    """
    recomputed: List[dict] = []
    for snapshot in groups_snapshot or []:
        if not _has_role_template(snapshot):
            recomputed.append(dict(snapshot))
            continue
        updated = dict(snapshot)
        updated["members"] = _recompute_group_members(snapshot, risk, operators)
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


def _personal_channels(groups_snapshot: List[dict], risk_id: str = "") -> List[str]:
    """汇总组快照中的个人渠道（rtx/mail/sms/voice），去重保序。

    notice_config 允许声明 wecom_group 作为渠道标记，但群接收对象是 {chat_id, bot_key, group_id}，
    由 wecom_groups 单独展开，故此处过滤掉 wecom_group，避免用用户名发群渠道。
    历史 V3 配置中的 weixin 不属于新链路渠道，跳过并记录日志，不能阻断同批其他合法渠道。
    """
    channels: List[str] = []
    unsupported_channels = set()
    for snapshot in groups_snapshot or []:
        for item in snapshot.get("channels") or []:
            channel = item.get("msg_type") if isinstance(item, dict) else item
            if not channel:
                continue
            if channel == NoticeChannel.WECOM_GROUP.value:
                continue
            if channel not in NoticeChannel.values:
                if channel not in unsupported_channels:
                    unsupported_channels.add(channel)
                    logger.warning(
                        "[NoticeTarget] skip unsupported notice channel channel=%s risk_id=%s",
                        channel,
                        risk_id,
                    )
                continue
            if channel not in channels:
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
    operators: Optional[List[str]],
) -> Tuple[List[Dict[str, str]], List[str]]:
    """
    确定某角色用于构建批次的成员与个人渠道。

    快照组存在时基于原始成员模板（raw_members）按最新处理人重建；解析后为空时
    回退旧字段（处理人取 current_operator，确认人取 confirmer），避免空快照吞掉通知。
    """
    snapshot = risk.notice_target_snapshot or {}
    groups_snapshot = snapshot.get(role) or []
    resolved_operators = list(operators) if operators is not None else list(risk.current_operator or [])
    if groups_snapshot:
        groups = _recomputed_groups(groups_snapshot, risk, resolved_operators)
        members = resolve_members(groups, risk=risk, operators=resolved_operators)
        if members:
            return members, _personal_channels(groups_snapshot, risk_id=risk.risk_id)
        # 角色成员展开为空（如处理人尚未产生）时，仍保留显式成员，避免整组被吞；
        # 若显式成员也为空再回退旧字段（邮件渠道）。
        explicit_members = _materialize_members(groups_snapshot)
        if explicit_members:
            return explicit_members, _personal_channels(groups_snapshot, risk_id=risk.risk_id)

    members = [
        {"type": MemberType.USER.value, "value": recipient}
        for recipient in resolve_from_snapshot_or_legacy(risk, role, operators=resolved_operators)
        if recipient
    ]
    return members, ["mail"]


def _merge_follower_batches(processor_batches: List[dict], follower_batches: List[dict]) -> List[dict]:
    """
    合并处理人与关注人批次：同渠道上关注人中去掉已被处理人覆盖的接收人（同人同渠道处理人优先）。

    - 个人渠道按接收人值去重（同一渠道的不同角色批次合并为一条）；
    - 企业微信群按 chat_id 去重（保留原 group 目标）；
    - 处理人批次在前，保证覆盖同一接收人。
    """
    merged = [dict(batch) for batch in processor_batches]
    personal_index = {batch["channel"]: batch for batch in merged if batch.get("channel") != "wecom_group"}
    wecom_index = next((batch for batch in merged if batch.get("channel") == "wecom_group"), None)
    for follower in follower_batches:
        channel = follower.get("channel")
        if channel == "wecom_group":
            if wecom_index is None:
                wecom_index = dict(follower)
                merged.append(wecom_index)
                continue
            existing = {item.get("chat_id") for item in wecom_index.get("receivers", []) if isinstance(item, dict)}
            for item in follower.get("receivers", []):
                if isinstance(item, dict) and item.get("chat_id") not in existing:
                    existing.add(item.get("chat_id"))
                    wecom_index["receivers"].append(item)
            continue
        target = personal_index.get(channel)
        if target is None:
            target = dict(follower)
            merged.append(target)
            personal_index[channel] = target
            continue
        covered = {
            member.get("value") for member in target.get("original_receivers", []) or [] if isinstance(member, dict)
        }
        covered.update(target.get("receivers", []))
        extra_members = [
            member
            for member in follower.get("original_receivers", []) or []
            if isinstance(member, dict) and member.get("value") not in covered
        ]
        if not extra_members:
            continue
        target["original_receivers"] = list(target.get("original_receivers", [])) + extra_members
        for member in extra_members:
            if member["value"] not in target["receivers"]:
                target["receivers"].append(member["value"])
    return merged


def build_notice_batches(
    risk: Risk,
    role: Union[str, Iterable[str]],
    operators: Optional[List[str]] = None,
    scene_id: Optional[int] = None,
) -> List[dict]:
    """
    按快照/回退字段展开通知批次：个人渠道批次 + 企业微信群批次。

    role 支持多角色（如 ["processor", "follower"]）：同渠道同人按处理人优先去重。
    - 邮箱成员仅进入 mail 批次，且受通知开关约束；
    - 企业微信群开关关闭时不生成 wecom_group 批次，避免生命周期钩子被校验异常阻断。
    """
    roles = [role] if isinstance(role, str) else list(role)
    primary_role = roles[0] if roles else "processor"
    snapshot = risk.notice_target_snapshot or {}
    operators = list(operators) if operators is not None else list(risk.current_operator or [])

    members, personal_channels = _resolve_role_members_and_channels(risk, primary_role, operators)
    groups_snapshot = snapshot.get(primary_role) or []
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
                "batch_key": f"{primary_role}:{channel}",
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
                    "batch_key": f"{primary_role}:wecom_group",
                    "receivers": group_targets,
                    "original_receivers": group_targets,
                }
            )

    # 多角色（处理人 + 关注人）：同渠道同人去重，处理人优先
    for extra_role in roles[1:]:
        extra_batches = build_notice_batches(risk, extra_role, operators=operators, scene_id=scene_id)
        if extra_batches:
            batches = _merge_follower_batches(batches, extra_batches)

    return batches


def sync_processor_snapshot(
    risk: Risk,
    operators: Optional[List[str]] = None,
) -> bool:
    """
    处理人变更后（转单/重开/确认/审批回退/关闭等）同步 notice_target_snapshot.processor。

    基于原始成员模板（raw_members，含 role token）按最新处理人重建 members；
    显式 user/email 成员原样保留。无 processor 快照时由发送期回退 current_operator。
    返回是否发生变更。
    """
    snapshot = risk.notice_target_snapshot or {}
    processor_groups = snapshot.get("processor") or []
    if not processor_groups:
        return False
    operators = list(operators) if operators is not None else list(risk.current_operator or [])
    updated_groups = _recomputed_groups(processor_groups, risk, operators)
    if updated_groups == processor_groups:
        return False
    updated_snapshot = dict(snapshot)
    updated_snapshot["processor"] = updated_groups
    risk.notice_target_snapshot = updated_snapshot
    return True


def sync_escalation_snapshot(
    risk: Risk,
    group: Optional[NoticeGroup],
    operators: Optional[List[str]] = None,
) -> bool:
    """
    升级组在建单后可能才确定（时限配置的 escalation.user_group_id），
    将升级用户组固化进 notice_target_snapshot.escalation（保留原始成员模板与渠道）。返回是否发生变更。
    """
    snapshot = risk.notice_target_snapshot or {}
    if not group:
        return False
    escalation = snapshot.get("escalation") or []
    existing_ids = {item.get("group_id") for item in escalation if isinstance(item, dict)}
    if group.group_id in existing_ids:
        return False
    operator_list = list(operators) if operators is not None else list(getattr(risk, "operator", None) or [])
    escalation = list(escalation) + [build_group_snapshot(group, risk=risk, operators=operator_list)]
    updated_snapshot = dict(snapshot)
    updated_snapshot["escalation"] = escalation
    risk.notice_target_snapshot = updated_snapshot
    return True
