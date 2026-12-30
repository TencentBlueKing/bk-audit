# -*- coding: utf-8 -*-
import abc
from typing import List, Union

from bk_resource import resource
from blueapps.utils.logger import logger
from django.core.exceptions import ValidationError
from django.db.models import QuerySet

from apps.notice.constants import (
    ROLE_OPERATOR,
    ROLE_OPERATOR_LEADER,
    ROLE_SCENE_ADMIN,
    ROLE_SCENE_USER,
    MemberType,
    MemberVariable,
)
from apps.notice.models import NoticeGroup
from apps.notice.utils import normalize_group_member


class MemberVariableParserBase(abc.ABC):
    def is_skip(self, member: object) -> bool:
        """默认跳过角色成员，由支持角色解析的子类覆盖。"""
        try:
            typed = normalize_group_member(member)
        except ValidationError:
            return True
        return typed["type"] == MemberType.ROLE.value and typed["value"] not in (
            ROLE_SCENE_ADMIN,
            ROLE_SCENE_USER,
        )

    @abc.abstractmethod
    def parse_member(self, member: object) -> List[str]:
        """解析成员"""
        raise NotImplementedError()

    def parse_role(self, role: str, group: NoticeGroup) -> List[str]:
        if role in (ROLE_OPERATOR, ROLE_OPERATOR_LEADER):
            return self.parse_member({"type": MemberType.ROLE.value, "value": role})
        if role in (ROLE_SCENE_ADMIN, ROLE_SCENE_USER):
            return self._resolve_scene_role(role, group)
        logger.warning("[NoticeGroupMember] unsupported role: %s, group_id=%s", role, getattr(group, "group_id", None))
        return []

    @staticmethod
    def _resolve_scene_role(role: str, group: NoticeGroup) -> List[str]:
        try:
            from services.web.scene.models import ResourceBindingScene

            group_id = getattr(group, "group_id", None)
            if group_id is None:
                return []
            binding = (
                ResourceBindingScene.objects.filter(
                    binding__resource_type="notice_group",
                    binding__resource_id=str(group_id),
                    scene__is_deleted=False,
                )
                .select_related("scene")
                .first()
            )
            if not binding or not binding.scene:
                return []
            field = "managers" if role == ROLE_SCENE_ADMIN else "users"
            return list(getattr(binding.scene, field, []) or [])
        except Exception as error:  # NOCC:broad-except(避免角色解析异常中断旧通知链路)
            logger.warning(
                "[NoticeGroupMember] resolve scene role failed: %s, group_id=%s, error=%s",
                role,
                getattr(group, "group_id", None),
                error,
            )
            return []

    def parse_group(self, group: NoticeGroup) -> List[str]:
        """
        处理组成员
        """

        parsed_members = set()
        for raw_member in group.group_member or []:
            try:
                member = normalize_group_member(raw_member)
            except ValidationError as error:
                logger.warning(
                    "[NoticeGroupMember] invalid member ignored: %s, group_id=%s, error=%s",
                    raw_member,
                    getattr(group, "group_id", None),
                    error,
                )
                continue
            if self.is_skip(member):
                continue
            if member["type"] == MemberType.ROLE.value:
                members = self.parse_role(member["value"], group)
            else:
                members = self.parse_member(member)
            parsed_members.update(_member for _member in members if _member)
        return list(parsed_members)

    def parse_groups(self, groups: Union[QuerySet["NoticeGroup"], List["NoticeGroup"]]) -> List[str]:
        """
        解析处理组成员
        """

        return list({member for group in groups for member in self.parse_group(group)})


class MemberVariableParser(MemberVariableParserBase):
    """
    成员变量解析器
    """

    def __init__(self, operators: List[str]):
        """
        :param operators: 责任人
        """

        self.operators = operators

    def parse_member(self, member: object) -> List[str]:
        raw = member.value if isinstance(member, MemberVariable) else member
        typed = normalize_group_member(raw)
        if typed["type"] in (MemberType.USER.value, MemberType.EMAIL.value):
            return [typed["value"]]
        if typed["type"] == MemberType.ROLE.value:
            role = typed["value"]
            if role == ROLE_OPERATOR:
                return list(self.operators)
            if role == ROLE_OPERATOR_LEADER:
                return [resource.user_manage.retrieve_leader(id=operator) for operator in self.operators]
        return []


class IgnoreMemberVariableParser(MemberVariableParserBase):
    """
    忽略成员变量解析器
    """

    def parse_member(self, member: object) -> List[str]:
        raw = member.value if isinstance(member, MemberVariable) else member
        try:
            typed = normalize_group_member(raw)
        except ValidationError:
            return []
        if typed["type"] in (MemberType.USER.value, MemberType.EMAIL.value):
            return [typed["value"]]
        return []
