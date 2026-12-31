# -*- coding: utf-8 -*-
from typing import List, Union

from django.db.models import QuerySet

from apps.notice.constants import MemberType
from apps.notice.models import NoticeGroup
from apps.notice.parser import MemberVariableParser
from services.web.risk.models import Risk


class RiskNoticeParser(MemberVariableParser):
    """风险人员解析器。

    处理人/关注人/确认人只解析内部用户与内置角色，邮箱成员仅用于通知渠道，
    不作为风险处理人；快照（parse_groups_snapshot）仍保留邮箱供通知使用。
    """

    def __init__(self, risk: Risk, include_email: bool = False):
        super().__init__(operators=risk.operator)
        self._risk = risk
        self.include_email = include_email

    def is_skip(self, member: str) -> bool:
        """对所有变量进行处理"""
        return False

    def parse_member(self, member: object) -> List[str]:
        if not self.include_email and isinstance(member, dict) and member.get("type") == MemberType.EMAIL.value:
            return []
        return super().parse_member(member)

    def parse_groups_snapshot(self, groups: Union[QuerySet[NoticeGroup], List[NoticeGroup]]) -> List[dict]:
        """
        快照通知组完整信息（成员解析为实际用户名，保留邮箱供通知使用）
        """
        snapshot_parser = RiskNoticeParser(risk=self._risk, include_email=True)
        snapshots = []
        for group in groups:
            snapshots.append(
                {
                    "group_id": group.group_id,
                    "group_name": group.group_name,
                    "group_member": snapshot_parser.parse_group(group),
                    "notice_config": group.notice_config,
                    "description": group.description,
                }
            )
        return snapshots
