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
import hashlib
from functools import cached_property
from typing import Any, List, Optional, Union

from bk_audit.constants.log import DEFAULT_EMPTY_VALUE
from bk_audit.log.models import AuditInstance
from blueapps.utils.logger import logger
from blueapps.utils.request_provider import get_request_username
from django.conf import settings
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import models
from django.db.models import Exists, Field, Max, OuterRef, Q, QuerySet
from django.db.models.functions import Substr
from django.db.models.signals import post_save  # noqa: E402
from django.dispatch import receiver  # noqa: E402
from django.utils.translation import gettext_lazy
from pydantic import BaseModel
from pydantic import Field as PydanticField
from pydantic import ValidationError as PydanticValidationError

from apps.meta.models import Tag
from apps.notice.constants import DeadlineStatus
from apps.permission.handlers.actions import ActionEnum, ActionMeta
from apps.permission.handlers.service import PermissionService
from core.models import OperateRecordModel, SoftDeleteModel, UUIDField
from core.sql.constants import FieldType
from core.sql.model import WhereCondition
from services.web.risk.constants import (
    LIST_RISK_FIELD_MAX_LENGTH,
    AnalyseReportStatus,
    AnalyseReportType,
    BkSecPushStatus,
    EventMappingFields,
    ItsmVersion,
    NL2RiskFilterLogStatus,
    RiskDisplayStatus,
    RiskLabel,
    RiskReportStatus,
    RiskStatus,
    RiskViewType,
    TicketNodeStatus,
)
from services.web.strategy_v2.models import (
    DispatchRule,
    Strategy,
    StrategyRule,
    StrategyTag,
)


def generate_risk_id() -> str:
    """ "
    年月日时分秒+6位随机码
    """
    now = datetime.datetime.now()
    risk_id = f"{now.strftime('%Y%m%d%H%M%S')}{('%.6f' % now.timestamp()).split('.')[1]}"
    # 使用 _objects（原始 manager）检查冲突，避免与软删除记录的主键冲突
    if Risk._objects.filter(risk_id=risk_id).exists():
        return generate_risk_id()
    return risk_id


class UserType(models.TextChoices):
    OPERATOR = "operator"
    NOTICE_USER = "notice_user"
    CONFIRMER = "confirmer"


class StrategyTagMixin:
    """
    提供策略标签相关能力
    """

    @cached_property
    def strategy_tags(self) -> QuerySet[Tag]:
        """
        返回策略关联的所有Tag对象的QuerySet
        """
        return Tag.objects.filter(strategy_tags__strategy_id=self.strategy_id)

    def get_tag_ids(self):
        """
        获取风险的标签ID列表

        Returns:
            List[int]: 标签ID列表
        """
        return list(self.strategy_tags.values_list("tag_id", flat=True))

    def get_tag_names(self):
        """
        获取风险的标签名称列表

        Returns:
            List[str]: 标签名称列表
        """
        return list(self.strategy_tags.values_list("tag_name", flat=True))

    @classmethod
    def prefetch_strategy_tags(cls, queryset: QuerySet["StrategyTagMixin"]):
        """
        预加载策略标签，避免N+1查询

        Args:
            queryset: Risk的QuerySet

        Returns:
            QuerySet: 预加载了策略标签的QuerySet
        """

        # 预加载策略和策略标签
        return queryset.select_related('strategy').prefetch_related(
            models.Prefetch(
                'strategy__tags',  # 使用StrategyTag的related_name
                queryset=StrategyTag.objects.select_related('tag'),
                to_attr='prefetched_tags',
            )
        )


class Risk(StrategyTagMixin, SoftDeleteModel):
    """
    Risk

    继承 SoftDeleteModel 以获得软删除能力：
    - is_deleted 字段标记删除
    - objects (SoftDeleteModelManager) 自动过滤 is_deleted=False
    - delete() 改为 UPDATE is_deleted=True，而非物理 DELETE
    - _objects 为原始 manager，可查到软删除记录（用于审计、主键冲突检查、资产同步）
    """

    risk_id = models.CharField(gettext_lazy("Risk ID"), primary_key=True, max_length=255, default=generate_risk_id)
    event_content = models.TextField(EventMappingFields.EVENT_CONTENT.description, null=True, blank=True)
    raw_event_id = models.CharField(EventMappingFields.RAW_EVENT_ID.description, max_length=255, db_index=True)
    strategy = models.ForeignKey(
        Strategy,
        db_constraint=False,
        verbose_name=EventMappingFields.STRATEGY_ID.description,
        on_delete=models.DO_NOTHING,
        related_name='risks',
    )
    event_evidence = models.TextField(EventMappingFields.EVENT_EVIDENCE.description, null=True, blank=True)
    event_type = models.JSONField(EventMappingFields.EVENT_TYPE.description, null=True, blank=True, default=list)
    event_data = models.JSONField(EventMappingFields.EVENT_DATA.description, null=True, blank=True)
    event_time = models.DateTimeField(EventMappingFields.EVENT_TIME.description, db_index=True)
    event_end_time = models.DateTimeField(
        EventMappingFields.EVENT_TIME.description, db_index=True, null=True, blank=True
    )
    event_source = models.CharField(
        EventMappingFields.EVENT_SOURCE.description, max_length=255, db_index=True, null=True, blank=True
    )
    operator = models.JSONField(EventMappingFields.OPERATOR.description, null=True, blank=True)
    status = models.CharField(
        gettext_lazy("Risk Status"), choices=RiskStatus.choices, default=RiskStatus.NEW, max_length=32, db_index=True
    )
    display_status = models.CharField(
        gettext_lazy("Display Status"),
        choices=RiskDisplayStatus.choices,
        default=RiskDisplayStatus.NEW,
        max_length=32,
        db_index=True,
    )
    rule_id = models.BigIntegerField(gettext_lazy("Risk Rule ID"), null=True, blank=True)
    rule_version = models.IntegerField(gettext_lazy("Risk Rule Version"), null=True, blank=True)
    origin_operator = models.JSONField(
        gettext_lazy("Origin Operator"), max_length=64, null=True, blank=True, default=list
    )
    current_operator = models.JSONField(
        gettext_lazy("Current Operator"), max_length=64, null=True, blank=True, default=list
    )
    notice_users = models.JSONField(gettext_lazy("Notice Users"), default=list, null=True, blank=True)
    risk_label = models.CharField(
        gettext_lazy("Risk Label"),
        max_length=32,
        default=RiskLabel.NORMAL,
        null=True,
        blank=True,
        choices=RiskLabel.choices,
    )
    last_operate_time = models.DateTimeField(gettext_lazy("Last Operate Time"), auto_now=True, db_index=True)
    title = models.TextField(gettext_lazy("Risk Title"), null=True, blank=True, default=None)
    manual_synced = models.BooleanField(gettext_lazy("手动建的单是否已同步"), default=True)
    auto_generate_report = models.BooleanField(
        gettext_lazy("是否开启自动生成报告"),
        default=True,
        help_text=gettext_lazy("开启后风险产生新事件时会自动生成报告"),
    )
    has_report = models.BooleanField(
        gettext_lazy("是否已生成报告"),
        default=False,
        db_index=True,
        help_text=gettext_lazy("任何流程为该风险生成报告后置为 True"),
    )
    strategy_rule = models.ForeignKey(
        StrategyRule,
        db_constraint=False,
        on_delete=models.DO_NOTHING,
        null=True,
        blank=True,
        related_name="risks",
        verbose_name=gettext_lazy("Strategy Rule"),
        help_text=gettext_lazy("命中的发现规则"),
    )
    dispatch_rule = models.ForeignKey(
        DispatchRule,
        db_constraint=False,
        on_delete=models.DO_NOTHING,
        null=True,
        blank=True,
        related_name="risks",
        verbose_name=gettext_lazy("Dispatch Rule"),
        help_text=gettext_lazy("命中的分派规则（仅全局策略）"),
    )
    scene_id = models.IntegerField(
        null=True,
        blank=True,
        db_index=True,
        verbose_name=gettext_lazy("Scene ID"),
        help_text=gettext_lazy("风险归属场景（固化到风险单，作为列表/权限/IAM/Provider 的唯一场景来源）"),
    )
    risk_level = models.CharField(
        gettext_lazy("Risk Level"),
        max_length=16,
        null=True,
        blank=True,
        help_text=gettext_lazy("风险等级（实例化）"),
    )
    risk_hazard = models.TextField(
        gettext_lazy("Risk Hazard"),
        null=True,
        blank=True,
        help_text=gettext_lazy("风险危害描述（实例化）"),
    )
    risk_guidance = models.TextField(
        gettext_lazy("Risk Guidance"),
        null=True,
        blank=True,
        help_text=gettext_lazy("处理指引（实例化）"),
    )
    confirmer = models.JSONField(
        gettext_lazy("Confirmer"),
        default=list,
        blank=True,
        help_text=gettext_lazy("确认人用户名 列表"),
    )
    notice_group_snapshot = models.JSONField(
        gettext_lazy("Notice Group Snapshot"),
        default=list,
        null=True,
        blank=True,
        help_text=gettext_lazy("关注人通知组完整信息快照，包含组ID、名称、成员、通知方式、描述"),
    )
    notice_target_snapshot = models.JSONField(
        gettext_lazy("通知目标快照"),
        default=dict,
        blank=True,
        help_text=gettext_lazy("按角色固化用户组引用快照"),
    )
    bksec_push_status = models.CharField(
        gettext_lazy("BKSEC Push Status"),
        max_length=32,
        choices=BkSecPushStatus.choices,
        default=BkSecPushStatus.NOT_PUSHED,
        db_index=True,
        help_text=gettext_lazy("BKSEC 推送状态：未推送 / 推送成功 / 推送失败"),
    )
    bksec_push_event_id = models.CharField(
        gettext_lazy("BKSEC Push Event ID"),
        max_length=255,
        null=True,
        blank=True,
        help_text=gettext_lazy("BKSEC 推送返回的事件 ID（WeSec 侧 event_id，非工单号），用于排查"),
    )
    bksec_ticket_finished = models.BooleanField(
        gettext_lazy("BKSEC Ticket Finished"),
        null=True,
        blank=True,
        default=None,
        help_text=gettext_lazy("BKSEC 工单是否已办结：None=存量未知，False=未办结，True=已办结"),
    )
    bksec_push_trace_id = models.CharField(
        gettext_lazy("BKSEC Push Trace ID"),
        max_length=255,
        null=True,
        blank=True,
        help_text=gettext_lazy("最近一次推送成功上报的发单 trace_id，用于办结上报校验"),
    )
    bksec_retired_trace_ids = models.JSONField(
        gettext_lazy("BKSEC Retired Trace IDs"),
        default=list,
        blank=True,
        help_text=gettext_lazy("已被新工单接管的旧 BKSEC trace_id，拒绝其迟到上报"),
    )

    def can_auto_generate_report(self) -> bool:
        """
        判断是否可以自动生成报告
        条件：
        1. 策略开启报告功能 (report_enabled)
        2. 策略开启自动渲染 (report_auto_render)
        3. 风险开启自动生成 (auto_generate_report)
        """
        return bool(self.strategy.report_enabled and self.strategy.report_auto_render and self.auto_generate_report)

    class Meta:
        verbose_name = gettext_lazy("Risk")
        verbose_name_plural = verbose_name
        ordering = ["-event_time"]
        index_together = [
            ["strategy", "raw_event_id", "status"],
            ["strategy", "event_time"],
            ["risk_id", "event_time"],
            ["risk_id", "last_operate_time"],
        ]
        indexes = [
            models.Index(fields=["strategy", "display_status", "event_time"], name="idx_risk_strategy_status_time"),
            # 软删除后修复覆盖索引失效：strategy_id 等值 + is_deleted 等值 + event_time 范围
            # 使 ListStrategy risk_count 子查询恢复 index-only scan（Using index）
            models.Index(fields=["strategy", "is_deleted", "event_time"], name="idx_risk_strategy_isdel_time"),
            # 按发现规则筛选风险
            models.Index(fields=["strategy_rule", "is_deleted", "event_time"], name="idx_risk_srule_isdel_time"),
            # 二次确认可见性过滤：先命中 display_status 索引收敛到小范围再做 confirmer 包含判断
            models.Index(
                fields=["display_status", "is_deleted", "last_operate_time"],
                name="idx_risk_dstatus_isdel_time",
            ),
            # 场景 ID 等值 + 软删除等值 + 时间范围查询（个人视图/场景视图基础列表）
            models.Index(fields=['scene_id', 'is_deleted', 'event_time'], name='idx_risk_scene_isdel_time'),
            # 场景 ID 等值 + 展示状态等值 + 时间范围查询（带状态过滤的场景列表）
            models.Index(fields=['scene_id', 'display_status', 'event_time'], name='idx_risk_scene_status_time'),
            models.Index(
                fields=['scene_id', 'is_deleted', 'display_status', 'event_time'], name='idx_risk_scene_del_status_time'
            ),
        ]

    # ──── 单一权限 ────

    @classmethod
    def iam_risk_filter(cls, action: Union[ActionMeta, str], username: Optional[str] = None) -> Q:
        """
        IAM 策略权限：仅返回用户在权限中心申请过的风险
        """

        return PermissionService(username=username or get_request_username()).get_risk_filter(action)

    @classmethod
    def local_risk_filter(
        cls,
        user_types: Optional[List[UserType]] = None,
        username: Optional[str] = None,
        authorized_at_start: Optional[datetime.datetime] = None,
    ) -> Q:
        """
        本地权限：通过 TicketPermission 授权的风险（处理人/关注人）
        """

        user_types = user_types or [UserType.NOTICE_USER, UserType.OPERATOR]
        permission_filters = {
            "user_type__in": user_types,
            "user": username or get_request_username(),
            "action": ActionEnum.LIST_RISK.id,
        }
        if authorized_at_start:
            permission_filters["authorized_at__gte"] = authorized_at_start
        return Q(risk_id__in=TicketPermission.objects.filter(**permission_filters).values("risk_id"))

    # ──── 组合权限 ────

    _IAM_ANY_Q = ~Q(pk=None)

    @classmethod
    def authed_risk_filter(
        cls,
        action: Union[ActionMeta, str],
        username: Optional[str] = None,
        *,
        local_user_types: Optional[List[UserType]] = None,
    ) -> Q:
        """
        组合权限：IAM 策略 + 本地 TicketPermission
        超管场景（IAM 返回 op=any）时直接使用 IAM 结果，跳过 OR 合并以避免索引失效。
        """

        iam_filter = cls.iam_risk_filter(action, username=username)
        if iam_filter == cls._IAM_ANY_Q:
            return iam_filter
        return cls.local_risk_filter(user_types=local_user_types, username=username) | iam_filter

    # ──── QuerySet 快捷方法 ────

    @classmethod
    def annotated_queryset(cls, queryset: Optional[QuerySet["Risk"]] = None) -> QuerySet["Risk"]:
        """
        返回带展示注解的 Risk 查询集。

        可接受外部 QuerySet 并在其上添加注解；无参调用时从 cls.objects 开始。
        """
        if queryset is None:
            queryset = cls.objects.all()
        return queryset.annotate(
            event_content_short=Substr("event_content", 1, LIST_RISK_FIELD_MAX_LENGTH),
            _has_report=Exists(RiskReport.objects.filter(risk_id=OuterRef("risk_id"))),
        ).defer("event_content")

    @classmethod
    def load_iam_authed_risks(cls, action: Union[ActionMeta, str], username: Optional[str] = None) -> QuerySet["Risk"]:
        """
        获取仅通过 IAM 权限过滤的风险集（不带展示注解）。
        """
        return cls.objects.filter(cls.iam_risk_filter(action, username=username))

    @classmethod
    def load_authed_risks(
        cls,
        action: Union[ActionMeta, str],
        username: Optional[str] = None,
        *,
        local_user_types: Optional[List[UserType]] = None,
    ) -> QuerySet["Risk"]:
        """
        获取通过组合权限（IAM + 本地）过滤的风险集（不带展示注解）。
        """
        return cls.objects.filter(cls.authed_risk_filter(action, username=username, local_user_types=local_user_types))

    @cached_property
    def last_history(self) -> Union["TicketNode", None]:
        from services.web.risk.handlers.ticket import (
            MisReport,
            ReOpenMisReport,
            RiskExperienceRecord,
        )
        from services.web.risk.whitelist.constants import WHITELIST_NODE_ACTION

        # MisReport / ReOpenMisReport：历史原因需跳过。
        # 加白节点（WhitelistApply）：审批留痕，不是流转状态节点。若不排除，详情里加白后
        # 会顶掉套餐审批/自动处理节点，MisReport、ForApprove 撤销原审批时会按它取错工单 ID 与 action。
        # 记经验节点（RiskExperienceRecord）：纯留痕（无 ticket/task）。若不排除，
        # load_task_id / load_approve_sn 会取空，导致重复建单/建任务。
        # 风险详情时间线（ticket_history）走 TicketNode 直查，不读 last_history，不受影响。
        skipped_actions = {
            MisReport.__name__,
            ReOpenMisReport.__name__,
            WHITELIST_NODE_ACTION,
            RiskExperienceRecord.__name__,
        }
        nodes = TicketNode.objects.filter(risk_id=self.risk_id, is_test=False).order_by("-timestamp")
        for node in nodes:
            if node.action not in skipped_actions:
                return node
        return TicketNode()

    def auth_users(self, action: str, users: List[str], user_type: str = UserType.OPERATOR) -> None:
        """
        授权相关用户查询权限
        """
        if not users:
            return

        # 流转时会重复授权。MySQL RR 下并发 INSERT IGNORE 已有记录仍可能死锁，
        # 只补缺失授权，保留唯一约束及冲突保护以处理查询后并发新增的记录。
        candidates = set(users)
        existing = TicketPermission.objects.filter(
            risk_id=self.risk_id, action=action, user_type=user_type, user__in=candidates
        ).values_list("user", flat=True)
        missing = sorted(candidates.difference(existing))
        if not missing:
            return

        TicketPermission.objects.bulk_create(
            objs=[
                TicketPermission(risk_id=self.risk_id, action=action, user_type=user_type, user=user)
                for user in missing
            ],
            ignore_conflicts=True,
        )

    @classmethod
    def fields(cls) -> List[Field]:
        """
        返回风险的字段
        """

        return cls._meta.fields


class ManualEvent(OperateRecordModel):
    """
    手工录入的风险事件，除了主键与风险Model一致
    """

    manual_event_id = models.BigAutoField(gettext_lazy("Manual Risk Event ID"), primary_key=True)
    event_content = models.TextField(EventMappingFields.EVENT_CONTENT.description, null=True, blank=True)
    raw_event_id = models.CharField(EventMappingFields.RAW_EVENT_ID.description, max_length=255, db_index=True)
    strategy = models.ForeignKey(
        Strategy,
        db_constraint=True,
        verbose_name=EventMappingFields.STRATEGY_ID.description,
        on_delete=models.DO_NOTHING,
        related_name='manual_events',
    )
    event_evidence = models.TextField(EventMappingFields.EVENT_EVIDENCE.description, null=True, blank=True)
    event_type = models.CharField(EventMappingFields.EVENT_TYPE.description, null=True, blank=True, max_length=255)
    event_data = models.JSONField(EventMappingFields.EVENT_DATA.description, null=True, blank=True)
    event_time = models.DateTimeField(EventMappingFields.EVENT_TIME.description, db_index=True)
    event_source = models.CharField(
        EventMappingFields.EVENT_SOURCE.description, max_length=255, db_index=True, null=True, blank=True
    )
    operator = models.CharField(EventMappingFields.OPERATOR.description, null=True, blank=True, max_length=255)
    status = models.CharField(
        gettext_lazy("Risk Status"), choices=RiskStatus.choices, default=RiskStatus.NEW, max_length=32, db_index=True
    )
    rule_id = models.BigIntegerField(gettext_lazy("Risk Rule ID"), null=True, blank=True)
    rule_version = models.IntegerField(gettext_lazy("Risk Rule Version"), null=True, blank=True)
    origin_operator = models.JSONField(
        gettext_lazy("Origin Operator"), max_length=64, null=True, blank=True, default=list
    )
    current_operator = models.JSONField(
        gettext_lazy("Current Operator"), max_length=64, null=True, blank=True, default=list
    )
    notice_users = models.JSONField(gettext_lazy("Notice Users"), default=list, null=True, blank=True)
    risk_label = models.CharField(
        gettext_lazy("Risk Label"),
        max_length=32,
        default=RiskLabel.NORMAL,
        null=True,
        blank=True,
        choices=RiskLabel.choices,
    )
    last_operate_time = models.DateTimeField(gettext_lazy("Last Operate Time"), auto_now=True, db_index=True)
    title = models.TextField(gettext_lazy("Risk Title"), null=True, blank=True, default=None)
    manual_synced = models.BooleanField(gettext_lazy("手动建的单是否已同步"), default=False)
    strategy_rule = models.ForeignKey(
        StrategyRule,
        db_constraint=False,
        on_delete=models.DO_NOTHING,
        null=True,
        blank=True,
        related_name="manual_events",
        verbose_name=gettext_lazy("Strategy Rule"),
        help_text=gettext_lazy("关联的发现规则"),
    )
    risk_level = models.CharField(
        gettext_lazy("Risk Level"),
        max_length=16,
        null=True,
        blank=True,
        help_text=gettext_lazy("风险等级（实例化）"),
    )
    risk_hazard = models.TextField(
        gettext_lazy("Risk Hazard"),
        null=True,
        blank=True,
        help_text=gettext_lazy("风险危害描述（实例化）"),
    )
    risk_guidance = models.TextField(
        gettext_lazy("Risk Guidance"),
        null=True,
        blank=True,
        help_text=gettext_lazy("处理指引（实例化）"),
    )

    class Meta:
        verbose_name = gettext_lazy("手动事件存储")
        verbose_name_plural = verbose_name
        ordering = ["-event_time"]
        index_together = [["strategy", "raw_event_id", "status"], ["strategy", "event_time"]]


class RiskAuditInstance(AuditInstance):
    """
    Risk Audit Instance
    """

    @property
    def instance_id(self):
        """
        实例ID
        @rtype: str
        """
        return getattr(self.instance, "risk_id", DEFAULT_EMPTY_VALUE)

    @property
    def instance_name(self):
        """
        实例名
        @rtype: str
        """
        return getattr(self.instance, "risk_id", DEFAULT_EMPTY_VALUE)

    @property
    def instance_data(self):
        """
        实例信息 JSON
        @rtype: dict
        """
        from services.web.risk.serializers import RiskInfoSerializer

        return RiskInfoSerializer(self.instance).data


def get_next_pa_id() -> int:
    pa = ProcessApplication.objects.all().order_by("-auto_id").first()
    if pa:
        return (pa.auto_id or 0) + 1
    return 1


class ProcessApplication(SoftDeleteModel):
    """
    处理套餐
    """

    id = models.BigAutoField(gettext_lazy("ID"), primary_key=True)
    uniq_id = UUIDField(gettext_lazy("UUID"), unique=True)
    name = models.CharField(gettext_lazy("Name"), max_length=64, db_index=True)
    sops_template_id = models.BigIntegerField(gettext_lazy("SOps Template ID"))
    need_approve = models.BooleanField(gettext_lazy("Need Approve"), default=True)
    approve_service_id = models.CharField(gettext_lazy("Approve Service ID"), max_length=64, null=True, blank=True)
    approve_config = models.JSONField(gettext_lazy("Approve Config"), null=True, blank=True)
    description = models.TextField(gettext_lazy("Description"), null=True, blank=True)
    is_enabled = models.BooleanField(gettext_lazy("Is Enabled"), default=True)
    is_builtin = models.BooleanField(
        gettext_lazy("Is Builtin"), default=False, help_text=gettext_lazy("系统内置套餐（如 BKSEC 发单），请勿删除或停用")
    )

    class Meta:
        verbose_name = gettext_lazy("Process Application")
        verbose_name_plural = verbose_name
        ordering = ["-updated_at"]


class RiskRule(SoftDeleteModel):
    """
    风险处理规则
    """

    id = models.BigAutoField(gettext_lazy("ID"), primary_key=True)
    uniq_id = UUIDField(gettext_lazy("UUID"), unique=True)
    rule_id = models.BigIntegerField(gettext_lazy("Rule ID"), db_index=True, null=True, blank=True)
    version = models.IntegerField(gettext_lazy("版本号"), null=True, blank=True)
    name = models.CharField(gettext_lazy("Risk Rule Name"), max_length=64, db_index=True)
    scope = models.JSONField(gettext_lazy("Rule Scope"))
    pa_id = models.BigIntegerField(gettext_lazy("Process Application ID"), db_index=True, null=True, blank=True)
    pa_params = models.JSONField(gettext_lazy("Process Application Params"), null=True, blank=True)
    auto_close_risk = models.BooleanField(gettext_lazy("Auto Close Risk"), default=True)
    priority_index = models.IntegerField(gettext_lazy("Priority Index"), default=0)
    is_enabled = models.BooleanField(gettext_lazy("Is Enabled"), default=True)
    auto_strategy_id = models.BigIntegerField(
        gettext_lazy("Auto Created By Strategy"),
        null=True,
        blank=True,
        db_index=True,
        help_text=gettext_lazy("策略 BKSEC 发单自动创建时记录来源策略 ID，非空表示系统自动规则"),
    )

    class Meta:
        verbose_name = gettext_lazy("Risk Rule")
        verbose_name_plural = verbose_name
        ordering = ["-updated_at"]
        unique_together = [["rule_id", "version"]]
        index_together = [["priority_index", "rule_id", "version"]]

    @classmethod
    def get_rule_or_404(cls, **kwargs) -> "RiskRule":
        rule = cls.objects.filter(**kwargs).order_by("-version").first()
        if rule:
            return rule
        raise cls.DoesNotExist()

    @classmethod
    def load_latest_rules(cls) -> QuerySet:
        max_versions = cls.objects.all().order_by().values("rule_id").annotate(max_version=Max("version"))
        q = Q()
        for v in max_versions:
            q |= Q(rule_id=v["rule_id"], version=v["max_version"])
        return cls.objects.filter(q)


class RiskRuleAuditInstance(AuditInstance):
    """
    Risk Rule Audit Instance
    """

    @property
    def instance_id(self):
        """
        实例ID
        @rtype: str
        """
        return getattr(self.instance, "rule_id", DEFAULT_EMPTY_VALUE)

    @property
    def instance_name(self):
        """
        实例名
        @rtype: str
        """
        return getattr(self.instance, "name", DEFAULT_EMPTY_VALUE)

    @property
    def instance_data(self):
        """
        实例信息 JSON
        @rtype: dict
        """
        from services.web.risk.serializers import RiskRuleInfoSerializer

        return RiskRuleInfoSerializer(self.instance).data


class RiskExperience(SoftDeleteModel):
    """
    Risk Experience
    """

    risk_id = models.CharField(gettext_lazy("Risk ID"), max_length=255, db_index=True)
    content = models.TextField(gettext_lazy("Risk Experience Content"))

    class Meta:
        verbose_name = gettext_lazy("Risk Experience")
        verbose_name_plural = verbose_name
        ordering = ["-id"]


class TicketNode(models.Model):
    """
    Ticket History
    """

    id = UUIDField(verbose_name=gettext_lazy("ID"), primary_key=True)
    risk_id = models.CharField(gettext_lazy("Risk ID"), max_length=255, db_index=True)
    operator = models.CharField(gettext_lazy("Operator"), max_length=255, db_index=True)
    current_operator = models.JSONField(gettext_lazy("Current Operator"), null=True, blank=True, default=list)
    action = models.CharField(gettext_lazy("Action"), max_length=64, db_index=True)
    timestamp = models.FloatField(gettext_lazy("Timestamp"), db_index=True)
    time = models.CharField(gettext_lazy("Time"), max_length=32)
    process_result = models.JSONField("Process Result", default=dict)
    extra = models.JSONField("Extra", default=dict)
    status = models.CharField(
        gettext_lazy("Status"),
        max_length=32,
        choices=TicketNodeStatus.choices,
        default=TicketNodeStatus.RUNNING,
        db_index=True,
    )
    itsm_version = models.CharField(
        gettext_lazy("Itsm Version"), max_length=32, choices=ItsmVersion.choices, default=ItsmVersion.V4
    )
    is_test = models.BooleanField(gettext_lazy("Is Test"), default=False, db_index=True)
    duration = models.IntegerField(
        gettext_lazy("Duration"),
        null=True,
        blank=True,
        db_index=True,
        help_text=gettext_lazy("处理耗时（秒），用于执行记录排序；未结束/缺失为 null"),
    )
    sops_start_time = models.FloatField(
        gettext_lazy("SOps Start Time"),
        null=True,
        blank=True,
        db_index=True,
        help_text=gettext_lazy("SOPS 实际开始时间（epoch 秒），用于执行记录筛选/排序；历史记录为空"),
    )
    pa_id = models.BigIntegerField(
        gettext_lazy("Process Application ID"),
        null=True,
        blank=True,
        db_index=True,
        help_text=gettext_lazy("执行时套餐快照，用于执行记录按套餐筛选；历史记录由迁移回填"),
    )
    sops_task_id = models.CharField(
        gettext_lazy("SOps Task ID"),
        max_length=255,
        blank=True,
        default="",
        db_index=True,
        help_text=gettext_lazy("SOPS 任务实例ID，用于 SOPS 回调定位节点"),
    )
    itsm_ticket_id = models.CharField(
        gettext_lazy("ITSM Ticket ID"),
        max_length=128,
        blank=True,
        default="",
        db_index=True,
        help_text=gettext_lazy("ITSM V4 工单ID，用于审批回调定位节点"),
    )
    callback_token = models.CharField(
        gettext_lazy("回调鉴权Token"),
        max_length=128,
        blank=True,
        default="",
        db_index=True,
        help_text=gettext_lazy("任务/工单级回调鉴权 token（SOPS 回调在 URL 中携带，ITSM 回调在报文体携带）"),
    )
    last_synced_at = models.DateTimeField(
        gettext_lazy("Last Synced At"),
        null=True,
        blank=True,
        db_index=True,
        help_text=gettext_lazy("最近一次回调落库或外部状态同步时间，用于回调超时对账"),
    )

    class Meta:
        verbose_name = gettext_lazy("Ticket History")
        verbose_name_plural = verbose_name
        ordering = ["-timestamp"]
        indexes = [
            models.Index(fields=["status", "timestamp"], name="risk_tn_status_time_idx"),
            models.Index(fields=["action", "sops_start_time"], name="risk_tn_act_start_idx"),
            models.Index(fields=["action", "pa_id", "sops_start_time"], name="risk_tn_act_pa_start_idx"),
            models.Index(fields=["action", "risk_id", "sops_start_time"], name="risk_tn_act_risk_start_idx"),
            models.Index(fields=["risk_id", "action", "status", "is_test"], name="risk_tn_risk_act_st_test_idx"),
        ]


class TicketPermission(models.Model):
    """
    Ticket Permission
    """

    risk_id = models.CharField(gettext_lazy("Risk ID"), max_length=255, db_index=True)
    action = models.CharField(gettext_lazy("Action"), max_length=32, db_index=True)
    user = models.CharField(gettext_lazy("User"), max_length=255, db_index=True)
    authorized_at = models.DateTimeField(gettext_lazy("Authorized Time"), auto_now_add=True, db_index=True)
    user_type = models.CharField(gettext_lazy("User Type"), choices=UserType.choices, max_length=32, db_index=True)

    class Meta:
        verbose_name = gettext_lazy("Ticket Permission")
        verbose_name_plural = verbose_name
        ordering = ["-id"]
        unique_together = [["risk_id", "action", "user", "user_type"]]
        indexes = [
            models.Index(fields=["user", "action", "user_type", "risk_id"], name="risk_tp_user_act_rid_idx"),
            models.Index(fields=["authorized_at", "id"], name="risk_tp_auth_id_idx"),
            models.Index(
                fields=["user", "action", "user_type", "authorized_at", "risk_id"],
                name="risk_tp_user_act_auth_rid_idx",
            ),
        ]


class RiskDeadlineInstance(OperateRecordModel):
    """
    风险时限实例

    保存风险创建时固化的时限快照与实际计时/催单/升级调度状态。
    - 新风险始终创建（时限未启用也写 cycle_no=1 占位，不产生催单/升级）；
    - 待确认不计时，首次进入待处理开始计时（deadline_started_at / due_at）；
    - 转单不重置；重开递增 cycle_no 并重置计时/催单次数/升级状态。
    """

    id = models.BigAutoField(gettext_lazy("ID"), primary_key=True)
    risk_id = models.CharField(gettext_lazy("风险ID"), max_length=255, db_index=True)
    strategy_id = models.BigIntegerField(gettext_lazy("策略ID"))
    # 命中的发现规则/分派规则 ID（规则无版本列，不记录版本）
    matched_rule_id = models.BigIntegerField(gettext_lazy("命中规则ID"), null=True, blank=True)
    # 原始时限配置快照（创建时固化，保留变量/token；解析后有效值见 resolved_duration 等）
    config_snapshot = models.JSONField(gettext_lazy("原始时限配置快照"), default=dict)
    resolved_duration = models.JSONField(gettext_lazy("解析后的有效时限"), default=dict)
    deadline_started_at = models.DateTimeField(gettext_lazy("计时开始时间"), null=True, blank=True)
    due_at = models.DateTimeField(gettext_lazy("到期时间"), null=True, blank=True, db_index=True)
    reminder_interval = models.JSONField(gettext_lazy("解析后的催单间隔"), default=dict)
    # null 表示催单次数不限
    reminder_max_count = models.IntegerField(gettext_lazy("催单次数上限"), null=True, blank=True)
    reminder_sent_count = models.IntegerField(gettext_lazy("已催单次数"), default=0)
    next_reminder_at = models.DateTimeField(gettext_lazy("下次催单时间"), null=True, blank=True, db_index=True)
    # 升级用户组 ID（调度/展示用；完整组配置快照在 Risk.notice_target_snapshot.escalation）
    escalation_user_group_id = models.BigIntegerField(gettext_lazy("升级用户组ID"), null=True, blank=True)
    escalation_at = models.DateTimeField(gettext_lazy("升级触发时间"), null=True, blank=True, db_index=True)
    escalation_sent_at = models.DateTimeField(gettext_lazy("升级通知发送时间"), null=True, blank=True)
    cycle_no = models.IntegerField(gettext_lazy("计时周期号"), default=1)
    status = models.CharField(
        gettext_lazy("状态"), choices=DeadlineStatus.choices, max_length=16, default=DeadlineStatus.PENDING.value
    )

    class Meta:
        db_table = "risk_deadline_instance"
        verbose_name = gettext_lazy("风险时限实例")
        verbose_name_plural = verbose_name
        ordering = ["-id"]
        unique_together = [["risk_id", "cycle_no"]]


class RiskEventSubscription(SoftDeleteModel):
    """
    风险事件订阅配置。

    - `token`: 对外暴露给订阅方的查询凭证，需唯一并可直接定位订阅记录；
    - `namespace`: 绑定 BKBase 命名空间，用于选择不同业务集群内的 Doris 结果表；
    - `condition`: 以 WhereCondition JSON 存储的筛选条件，运行时会解析为 Pydantic 对象；
    - `is_enabled`: 控制订阅是否可被拉取，关闭时任何 token 查询都会走 NotFound。
    """

    token = UUIDField(gettext_lazy("订阅 Token"), unique=True, db_index=True)
    name = models.CharField(gettext_lazy("配置名称"), max_length=128, blank=True, default="")
    namespace = models.CharField(
        gettext_lazy("命名空间"),
        max_length=64,
        default=settings.DEFAULT_NAMESPACE,
        db_index=True,
    )
    description = models.TextField(gettext_lazy("描述"), blank=True, default="")
    condition = models.JSONField(gettext_lazy("筛选条件"), default=dict, blank=True)
    is_enabled = models.BooleanField(gettext_lazy("是否启用"), default=True)

    class Meta:
        verbose_name = gettext_lazy("风险事件订阅")
        verbose_name_plural = verbose_name
        ordering = ["-updated_at"]

    def __str__(self):
        return f"{self.name or self.token}"

    @staticmethod
    def validate_condition_dict(condition: dict | None) -> WhereCondition | None:
        """
        将存储的 dict 验证并转换为 WhereCondition。

        - condition 为空时返回 None；
        - 有内容时使用 Pydantic model_validate 解析，失败则抛 DjangoValidationError。
        """
        if not condition:
            return None
        try:
            parsed = WhereCondition.model_validate(condition)
            normalized = RiskEventSubscription._sanitize_condition(parsed)
            RiskEventSubscription._validate_json_paths(normalized)
            return normalized
        except PydanticValidationError as exc:  # pragma: no cover - 防御性
            error_messages = []
            for err in exc.errors():
                loc = ".".join(str(part) for part in err.get("loc", [])) or "condition"
                error_messages.append(f"{loc}: {err.get('msg')}")
            raise DjangoValidationError({"condition": error_messages or ["invalid condition"]}) from exc

    @staticmethod
    def _sanitize_condition(condition: WhereCondition | None) -> WhereCondition | None:
        """
        递归移除空的条件节点，确保不会出现空 AND/OR 组。
        """
        if condition is None:
            return None

        # 清理子节点
        sanitized_children = []
        for child in condition.conditions:
            sanitized_child = RiskEventSubscription._sanitize_condition(child)
            if sanitized_child and (sanitized_child.condition or sanitized_child.conditions):
                sanitized_children.append(sanitized_child)

        condition.conditions = sanitized_children

        # 当前节点既没有 condition 也没有子节点 => 视为 None
        if not condition.condition and not condition.conditions:
            return None
        return condition

    @staticmethod
    def _validate_json_paths(condition: WhereCondition | None) -> None:
        """
        确保携带 keys 的字段为合法 JSON 路径，并补全默认类型。
        """
        if not condition:
            return

        stack = [condition]
        while stack:
            current = stack.pop()
            if current.condition and current.condition.field:
                field = current.condition.field
                if field.keys:
                    RiskEventSubscription._assert_valid_keys(field.keys)
                    if not field.field_type:
                        field.field_type = FieldType.STRING
            stack.extend(current.conditions or [])

    @staticmethod
    def _assert_valid_keys(keys: list[str]) -> None:
        """
        校验 JSON path keys，要求为非空字符串列表。
        """
        if not isinstance(keys, list) or not keys:
            raise DjangoValidationError({"condition": ["JSON path 必须是非空字符串数组"]})
        cleaned = []
        for key in keys:
            if not isinstance(key, str):
                raise DjangoValidationError({"condition": ["JSON path 仅支持字符串 key"]})
            stripped = key.strip()
            if not stripped:
                raise DjangoValidationError({"condition": ["JSON path 不允许空字符串"]})
            cleaned.append(stripped)
        keys.clear()
        keys.extend(cleaned)

    def get_where_condition(self) -> WhereCondition | None:
        """
        获取订阅的筛选条件，自动调用 validate_condition_dict 做校验。
        """
        return self.validate_condition_dict(self.condition)

    def set_where_condition(self, where: WhereCondition | None) -> None:
        """
        将 WhereCondition 序列化为 JSON 存储；没有条件时写入空 dict。
        """
        self.condition = where.model_dump(exclude_none=True) if where else {}


class RiskReport(OperateRecordModel):
    """
    风险报告表
    """

    risk = models.OneToOneField(
        Risk,
        on_delete=models.CASCADE,
        related_name="report",
        verbose_name=gettext_lazy("关联风险"),
        primary_key=True,
    )

    content = models.TextField(
        verbose_name=gettext_lazy("报告内容"),
        blank=True,
        default="",
    )

    status = models.CharField(
        verbose_name=gettext_lazy("报告状态"),
        max_length=20,
        choices=RiskReportStatus.choices,
        default=RiskReportStatus.AUTO,
    )

    class Meta:
        verbose_name = gettext_lazy("风险报告")
        verbose_name_plural = verbose_name

    def __str__(self):
        return f"RiskReport({self.risk_id})"


class AnalyseReportScenario(SoftDeleteModel):
    """
    AI分析报告场景配置

    存储不同报告类型对应的 Agent Prompt 模板。
    内置场景（is_builtin=True）不可删除，用户可新增自定义场景。
    """

    scenario_id = models.BigAutoField(gettext_lazy("场景ID"), primary_key=True)
    scenario_key = models.CharField(
        gettext_lazy("场景标识"),
        max_length=64,
        unique=True,
        db_index=True,
    )
    name = models.CharField(gettext_lazy("场景名称"), max_length=128)
    description = models.TextField(
        gettext_lazy("场景描述"),
        blank=True,
        default="",
        help_text=gettext_lazy("前端展示的描述文字"),
    )
    report_type = models.CharField(
        gettext_lazy("报告类型"),
        max_length=32,
        choices=AnalyseReportType.choices,
        db_index=True,
    )
    is_builtin = models.BooleanField(gettext_lazy("是否内置"), default=False)
    system_prompt = models.TextField(
        gettext_lazy("Agent System Prompt"),
        help_text=gettext_lazy("发送给Agent的系统提示词模板"),
    )
    priority = models.IntegerField(gettext_lazy("排序权重"), default=0)
    is_enabled = models.BooleanField(gettext_lazy("是否启用"), default=True)

    class Meta:
        db_table = "risk_analysereportscenario"
        verbose_name = gettext_lazy("AI报告场景配置")
        verbose_name_plural = verbose_name
        ordering = ["-is_builtin", "-priority", "-created_at"]


class AnalyseReportAgentRequestInfo(BaseModel):
    user: str = PydanticField(..., description="调用 Agent 使用的用户标识")
    input: dict[str, Any] = PydanticField(..., description="传给 Agent 的业务输入参数")
    execute_kwargs: dict[str, Any] = PydanticField(..., description="调用 Agent 时使用的执行参数")


class AnalyseReportExecutionInfo(BaseModel):
    started_at: str = PydanticField(..., description="报告生成任务开始时间，ISO 8601 格式")
    ended_at: str | None = PydanticField(None, description="报告生成任务结束时间，ISO 8601 格式")
    duration_seconds: float | None = PydanticField(None, description="报告生成任务耗时，单位秒")

    @classmethod
    def build(
        cls, started_at: datetime.datetime, ended_at: datetime.datetime | None = None
    ) -> "AnalyseReportExecutionInfo":
        data = {"started_at": started_at.isoformat()}
        if ended_at is not None:
            data["ended_at"] = ended_at.isoformat()
            data["duration_seconds"] = round((ended_at - started_at).total_seconds(), 3)
        return cls(**data)


class AnalyseReportErrorInfo(BaseModel):
    error_type: str = PydanticField(..., description="异常类型名称")
    error_message: str = PydanticField(..., description="异常错误信息")
    retry_count: int = PydanticField(..., description="当前已重试次数")
    max_retries: int | None = PydanticField(None, description="任务允许的最大重试次数")


class AnalyseReportExtraInfo(BaseModel):
    agent_request: AnalyseReportAgentRequestInfo | None = PydanticField(None, description="报告生成时传给 Agent 的请求信息")
    execution: AnalyseReportExecutionInfo = PydanticField(..., description="报告生成任务执行耗时信息")
    error: AnalyseReportErrorInfo | None = PydanticField(None, description="报告最终失败时的错误信息")

    @classmethod
    def build(
        cls,
        started_at: datetime.datetime,
        ended_at: datetime.datetime | None = None,
        agent_request: AnalyseReportAgentRequestInfo | None = None,
        error: AnalyseReportErrorInfo | None = None,
    ) -> "AnalyseReportExtraInfo":
        return cls(
            agent_request=agent_request,
            execution=AnalyseReportExecutionInfo.build(started_at=started_at, ended_at=ended_at),
            error=error,
        )


class AnalyseReport(OperateRecordModel):
    """
    风险AI分析报告

    由 Analyse Agent 基于风险搜索结果异步生成的分析报告。
    """

    report_id = models.BigAutoField(gettext_lazy("报告ID"), primary_key=True)
    title = models.CharField(gettext_lazy("报告标题"), max_length=255)
    report_type = models.CharField(
        gettext_lazy("报告类型"),
        max_length=32,
        choices=AnalyseReportType.choices,
        db_index=True,
    )
    content = models.TextField(gettext_lazy("报告内容(Markdown)"), blank=True, default="")
    scenario = models.ForeignKey(
        AnalyseReportScenario,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name=gettext_lazy("关联场景"),
        related_name="reports",
        db_constraint=False,
    )
    analysis_scope = models.TextField(gettext_lazy("分析范围"), blank=True, default="")
    risk_count = models.IntegerField(gettext_lazy("关联风险条数"), default=0)
    status = models.CharField(
        gettext_lazy("报告状态"),
        max_length=20,
        choices=AnalyseReportStatus.choices,
        default=AnalyseReportStatus.GENERATING,
        db_index=True,
    )
    task_id = models.CharField(gettext_lazy("Celery任务ID"), max_length=255, blank=True, default="")
    title_generating = models.BooleanField(gettext_lazy("AI标题生成中"), default=False, db_index=True)
    title_task_id = models.CharField(
        gettext_lazy("标题生成Celery任务ID"), max_length=255, blank=True, default="", db_index=True
    )
    prompt_params = models.JSONField(
        gettext_lazy("Prompt参数"),
        default=dict,
        blank=True,
        help_text=gettext_lazy("用于后端筛选并绑定报告风险的参数"),
    )
    custom_prompt = models.TextField(gettext_lazy("自定义分析描述"), blank=True, default="")
    extra_info = models.JSONField(
        gettext_lazy("额外信息"),
        default=dict,
        blank=True,
        help_text=gettext_lazy("报告生成失败原因等附加信息"),
    )

    class Meta:
        db_table = "risk_analysereport"
        verbose_name = gettext_lazy("AI分析报告")
        verbose_name_plural = verbose_name
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["report_type", "-created_at"], name="risk_analysereport_rt_ca"),
            models.Index(fields=["status", "-created_at"], name="risk_analysereport_st_ca"),
        ]


class AnalyseReportRisk(models.Model):
    """
    AI分析报告与风险单的关联关系

    独立多对多关联表：
    - 正向：报告 → 关联的风险列表
    - 反向：风险 → 关联的所有AI报告（反查）
    """

    id = models.BigAutoField(gettext_lazy("ID"), primary_key=True)
    report = models.ForeignKey(
        AnalyseReport,
        on_delete=models.CASCADE,
        related_name="report_risks",
        verbose_name=gettext_lazy("关联报告"),
        db_constraint=False,
    )
    risk_id = models.CharField(
        gettext_lazy("风险ID"),
        max_length=255,
        db_index=True,
    )
    created_at = models.DateTimeField(gettext_lazy("创建时间"), auto_now_add=True)

    class Meta:
        db_table = "risk_analysereportrisk"
        verbose_name = gettext_lazy("AI报告-风险关联")
        verbose_name_plural = verbose_name
        unique_together = [["report", "risk_id"]]
        indexes = [
            models.Index(fields=["risk_id"], name="risk_analysereportrisk_rid"),
        ]


@receiver(post_save, sender=RiskReport)
def sync_risk_has_report(sender, instance: RiskReport, created: bool, **kwargs):
    """
    当 RiskReport 被创建或保存时，将对应 Risk.has_report 置为 True。
    无论通过哪个入口（手动创建/编辑、Celery 自动生成）生成报告，均会触发。
    """
    Risk.objects.filter(risk_id=instance.risk_id).update(has_report=True)


class NL2RiskFilterLog(OperateRecordModel):
    """
    NL2RiskFilter 查询历史日志

    记录每次自然语言生成风险筛选条件的请求参数、响应结果和状态，
    用于前端展示最近查询和后续调优排查。
    """

    query = models.CharField(gettext_lazy("查询文本"), max_length=2048)
    query_hash = models.CharField(gettext_lazy("查询文本哈希"), max_length=64, blank=True, default="")
    request_params = models.JSONField(gettext_lazy("请求参数"), default=dict)
    response_data = models.JSONField(gettext_lazy("响应数据"), default=dict)
    status = models.CharField(
        gettext_lazy("状态"),
        max_length=32,
        choices=NL2RiskFilterLogStatus.choices,
        default=NL2RiskFilterLogStatus.SUCCESS,
        db_index=True,
    )
    error_message = models.TextField(gettext_lazy("错误信息"), blank=True, default="")
    risk_view_type = models.CharField(
        gettext_lazy("风险视图类型"),
        max_length=32,
        choices=RiskViewType.choices,
        blank=True,
        default=RiskViewType.ALL,
        db_index=True,
    )

    @staticmethod
    def build_query_hash(query: str) -> str:
        """生成查询文本哈希，用于长 query 的索引查询。"""
        return hashlib.sha256((query or "").encode("utf-8")).hexdigest()

    def save(self, *args, **kwargs):
        update_fields = kwargs.get("update_fields")
        if not self.query_hash or (update_fields is not None and "query" in update_fields):
            self.query_hash = self.build_query_hash(self.query)
            if update_fields is not None:
                kwargs["update_fields"] = set(update_fields) | {"query_hash"}
        super().save(*args, **kwargs)

    @classmethod
    def save_nl2risk_filter_log(
        cls,
        username: str,
        query: str,
        request_params: dict,
        response_data: Optional[dict] = None,
        status: str = NL2RiskFilterLogStatus.SUCCESS,
        error_message: str = "",
        risk_view_type: str = RiskViewType.ALL,
        result: Optional[str] = None,
        message: str = "",
    ) -> None:
        """
        持久化一条 NL2RiskFilter 查询日志。

        采用 fail-silent 策略：记录失败不影响主流程返回。
        """
        payload = dict(response_data or {})
        if result is not None:
            payload["result"] = result
        if message:
            payload["message"] = message

        try:
            raw_query = query or ""
            log = cls(
                query=raw_query[:2048],
                query_hash=cls.build_query_hash(raw_query),
                request_params=request_params or {},
                response_data=payload,
                status=status,
                error_message=(error_message or "")[:65535],
                risk_view_type=risk_view_type,
                created_by=username,
                updated_by=username,
            )
            log.save()
        except Exception:  # pylint: disable=broad-except
            logger.exception("[NL2RiskFilter] Failed to save query log")

    class Meta:
        db_table = "risk_nl2riskfilterlog"
        verbose_name = gettext_lazy("NL2RiskFilter查询日志")
        verbose_name_plural = verbose_name
        ordering = ["-created_at"]
        index_together = [["status", "created_at"]]
        indexes = [
            models.Index(fields=["created_by", "status", "query_hash", "id"], name="risk_nl2log_user_st_qh_id"),
        ]
