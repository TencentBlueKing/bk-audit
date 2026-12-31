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
from typing import List, Optional, Union

from bk_audit.log.models import AuditInstance
from bk_resource.utils.common_utils import get_md5
from django.db import models
from django.db.models import QuerySet
from django.utils.translation import gettext_lazy

from apps.notice.constants import (
    ROLE_OPERATOR,
    ROLE_OPERATOR_LEADER,
    ConvergeBucketStatus,
    ConvergeStatus,
    EventType,
    MemberType,
    MemberVariable,
    NoticeChannel,
    RelateType,
    TemplateChannel,
    TemplateType,
)
from apps.notice.utils import mask_sensitive_data, validate_new_chain_notice_log
from core.models import OperateRecordModel, SoftDeleteModel
from core.sanitiers import BaseSanitizer


class NoticeContentConfig:
    """
    通知内容配置
    """

    def __init__(self, key: str, name: str, value: str, sanitizer: Optional[BaseSanitizer] = None):
        """
        初始化
        :param key: 配置键
        :param key: 渲染值
        :param name: 显示名称
        :param sanitizer: 渲染值过滤器
        """
        self.key = key
        self.display_name = name
        self._value = value
        self.sanitizer = sanitizer

    @property
    def value(self):
        return self.sanitizer.sanitize(self._value) if self.sanitizer else self._value


class NoticeContent:
    """
    通知内容
    """

    def __init__(self, *content_configs: NoticeContentConfig):
        self.content_configs = content_configs

    def to_string(self) -> str:
        data = [
            (
                "{}: {}".format(content_config.display_name, content_config.value)
                if content_config.display_name
                else content_config.value
            )
            for content_config in self.content_configs
        ]
        return "\n".join(data)

    def __str__(self):
        return self.to_string()


class NoticeButton:
    """
    通知按钮
    """

    def __init__(self, text: str, url: str):
        self.text = text
        self.url = url


class NoticeGroupAuditInstance(AuditInstance):
    """
    审计实例 - 通知组
    """

    def __init__(self, instance: "NoticeGroup"):
        super().__init__(instance=instance)
        self.instance = instance

    @property
    def instance_id(self):
        return self.instance.group_id

    @property
    def instance_name(self):
        return self.instance.group_name

    @property
    def instance_data(self):
        from apps.notice.serializers import NoticeGroupInfoSerializer

        return mask_sensitive_data(NoticeGroupInfoSerializer(self.instance).data)


class NoticeGroup(SoftDeleteModel):
    """
    通知组

    group_member 结构升级为带类型成员：
    - 新结构：[{"type": "user|role|email", "value": "..."}]，type 取值见 MemberType
    - 旧数据：["username", "$OPERATOR", "$OPERATOR_LEADER"]（依赖 MemberVariable 常量）
    """

    group_id = models.BigAutoField(gettext_lazy("通知组ID"), primary_key=True)
    group_name = models.CharField(gettext_lazy("通知组名称"), max_length=64, db_index=True)
    group_member = models.JSONField(gettext_lazy("通知组成员"), default=list)
    notice_config = models.JSONField(gettext_lazy("通知配置"), default=list)
    description = models.TextField(gettext_lazy("描述"), null=True, blank=True)
    # 群绑定列表：[{mode, chat_id, name, bot_key(服务端加密存储), last_error}]
    # mode 取值见 WecomGroupMode：bind=绑定已有群（当前唯一可用模式）/ create=一键拉群（仅占位）
    wecom_groups = models.JSONField(gettext_lazy("群聊绑定"), default=list, blank=True)
    # 仅系统组为 true（不含仅靠名称判断）
    is_system = models.BooleanField(gettext_lazy("是否系统组"), default=False)

    class Meta:
        verbose_name = gettext_lazy("通知组")
        verbose_name_plural = verbose_name
        ordering = ["-group_id"]

    @property
    def audit_instance(self):
        return NoticeGroupAuditInstance(self)

    @staticmethod
    def normalize_member(member: Union[dict, str]) -> dict:
        """把成员归一化为 {"type", "value"}；兼容旧字符串与成员变量。"""
        if isinstance(member, dict):
            member_type = member.get("type") or MemberType.USER.value
            return {"type": member_type, "value": str(member.get("value") or "")}
        if member == MemberVariable.OPERATOR.value:
            return {"type": MemberType.ROLE.value, "value": ROLE_OPERATOR}
        if member == MemberVariable.OPERATOR_LEADER.value:
            return {"type": MemberType.ROLE.value, "value": ROLE_OPERATOR_LEADER}
        return {"type": MemberType.USER.value, "value": str(member)}

    @staticmethod
    def _member_value(member: Union[dict, str]) -> str:
        """
        从成员项提取用于去重/展示的原始 value。

        兼容旧数据（纯字符串）与新数据（{"type": "user|role|email", "value": "..."}）；
        dict 取 value，字符串原样返回，非预期结构返回空串避免集合推导不可哈希报错。
        """
        if isinstance(member, dict):
            return str(member.get("value") or "")
        if isinstance(member, str):
            return member
        return ""

    @property
    def members(self) -> List[str]:
        """
        处理组成员（兼容新旧结构，去重后返回 value 列表）
        """

        return list({self._member_value(member) for member in (self.group_member or []) if self._member_value(member)})

    @classmethod
    def parse_members(cls, groups: Union[QuerySet["NoticeGroup"], List["NoticeGroup"]]) -> List[str]:
        """
        解析处理组成员（兼容新旧结构）
        """

        return list({member for group in groups for member in group.members})


class NoticeLog(OperateRecordModel):
    """
    消息记录
    """

    log_id = models.BigAutoField(gettext_lazy("ID"), primary_key=True)
    msg_type = models.CharField(gettext_lazy("发送方式"), max_length=255)
    title = models.TextField(gettext_lazy("标题"), null=True, blank=True)
    content = models.TextField(gettext_lazy("内容"), null=True, blank=True)
    md5 = models.CharField(gettext_lazy("消息Hash值"), max_length=255)
    receivers = models.JSONField(gettext_lazy("收件人"), null=True, blank=True)
    send_at = models.BigIntegerField(gettext_lazy("发送时间"))
    trace_id = models.CharField(gettext_lazy("Trace ID"), null=True, blank=True, max_length=255)
    is_success = models.BooleanField(gettext_lazy("是否成功"), default=False)
    is_duplicate = models.BooleanField(gettext_lazy("是否重复"), default=False)
    extra = models.TextField(gettext_lazy("拓展信息"), null=True, blank=True)

    class Meta:
        verbose_name = gettext_lazy("消息记录")
        verbose_name_plural = verbose_name
        ordering = ["-log_id"]
        index_together = [["md5", "send_at"]]

    @classmethod
    def build_hash(cls, receivers: list, msg_type: str, title: str, content: NoticeContent) -> str:
        return get_md5({"receiver": receivers, "msg_type": msg_type, "title": title, "content": content.to_string()})


class NoticeLogV2QuerySet(models.QuerySet):
    def bulk_create(self, objs, *args, **kwargs):
        objs = list(objs)
        for obj in objs:
            obj.validate_new_chain_fields()
        return super().bulk_create(objs, *args, **kwargs)


class NoticeLogV2(models.Model):
    """
    消息记录 V2
    """

    objects = NoticeLogV2QuerySet.as_manager()

    id = models.BigAutoField(gettext_lazy("ID"), primary_key=True)
    relate_type = models.CharField(gettext_lazy("关联类型"), choices=RelateType.choices, max_length=16, db_index=True)
    relate_id = models.CharField(gettext_lazy("关联ID"), max_length=64, null=True, blank=True, db_index=True)
    agg_key = models.CharField(gettext_lazy("聚合标识"), max_length=64, null=True, blank=True, db_index=True)
    msg_type = models.JSONField(gettext_lazy("消息类型"), default=list)
    receivers = models.JSONField(gettext_lazy("接收人"), default=list)
    title = models.TextField(gettext_lazy("消息标题"), null=True, blank=True)
    content = models.TextField(gettext_lazy("消息内容"), null=True, blank=True)
    create_at = models.DateTimeField(gettext_lazy("创建时间"), auto_now_add=True, db_index=True)
    schedule_at = models.DateTimeField(gettext_lazy("发送时间"), null=True, blank=True, db_index=True)
    schedule_result = models.BooleanField(gettext_lazy("发送结果"), null=True, blank=True, db_index=True)
    debug_info = models.TextField(gettext_lazy("发送调试信息"), null=True, blank=True)
    event_type = models.CharField(
        gettext_lazy("事件类型"), choices=EventType.choices, max_length=32, null=True, blank=True, db_index=True
    )
    # 未展开的原始接收对象（审计用，带 type；receivers 为解析、展开、去重后的最终接收人列表）
    original_receivers = models.JSONField(gettext_lazy("原始接收对象"), default=list, blank=True)
    converge_status = models.CharField(
        gettext_lazy("收敛状态"), choices=ConvergeStatus.choices, max_length=16, default=ConvergeStatus.NORMAL.value
    )
    is_test = models.BooleanField(gettext_lazy("是否测试发送"), default=False)
    # 发送任务抢占时间：send_notice_batch 处理前原子抢占，避免正常任务与补偿任务重复发送；
    # 超时未完成（任务丢失/卡死）时补偿任务可重新抢占。历史行不主动回填。
    claim_at = models.DateTimeField(gettext_lazy("发送抢占时间"), null=True, blank=True, db_index=True)
    # 幂等键哈希（明文键 sha256 后的 64 位十六进制）；旧行/非幂等行为 NULL
    dedup_key = models.CharField(gettext_lazy("幂等键"), max_length=64, null=True, blank=True, unique=True)

    class Meta:
        verbose_name = gettext_lazy("通知记录")
        verbose_name_plural = verbose_name
        ordering = ["-id"]
        index_together = [
            ["relate_type", "agg_key", "schedule_at", "create_at"],
        ]

    def validate_new_chain_fields(self):
        if self.event_type is not None:
            validate_new_chain_notice_log(
                event_type=self.event_type,
                msg_type=self.msg_type,
                converge_status=self.converge_status,
            )

    def clean(self):
        super().clean()
        self.validate_new_chain_fields()

    def save(self, *args, **kwargs):
        self.validate_new_chain_fields()
        super().save(*args, **kwargs)


class NoticeConvergenceRule(OperateRecordModel):
    """
    消息收敛规则

    配置平台级消息收敛规则（CRUD、启停、冲突校验、操作日志）。
    同一 event_type 只能属于一条启用规则（服务层校验，不建唯一索引）。
    """

    id = models.BigAutoField(gettext_lazy("ID"), primary_key=True, auto_created=True, serialize=False)
    name = models.CharField(gettext_lazy("规则名称"), max_length=64)
    event_types = models.JSONField(gettext_lazy("适用通知类型"), default=list)
    window_minutes = models.PositiveIntegerField(gettext_lazy("收敛窗口（分钟）"), default=5)
    enabled = models.BooleanField(gettext_lazy("是否启用"), default=True)

    class Meta:
        verbose_name = gettext_lazy("消息收敛规则")
        verbose_name_plural = verbose_name
        ordering = ["-id"]


class NoticeConvergenceBucket(models.Model):
    """
    持久化收敛窗口（活跃桶，临时表，不继承 OperateRecordModel）

    保存收敛窗口状态、收敛规则快照与关联的通知批次引用，窗口落库、重启不丢；
    成功结算后删除桶。
    """

    id = models.BigAutoField(gettext_lazy("ID"), primary_key=True, auto_created=True, serialize=False)
    event_type = models.CharField(gettext_lazy("事件类型"), choices=EventType.choices, max_length=32)
    final_recipient = models.CharField(gettext_lazy("最终接收对象"), max_length=128)
    channel = models.CharField(gettext_lazy("渠道"), choices=NoticeChannel.choices, max_length=16)
    # 无场景用固定占位 0，不用 NULL
    scene_id = models.IntegerField(gettext_lazy("场景ID"), default=0)
    rule_snapshot = models.JSONField(gettext_lazy("收敛规则快照"), default=dict)
    notice_log_ids = models.JSONField(gettext_lazy("关联通知行ID列表"), default=list)
    window_start = models.DateTimeField(gettext_lazy("窗口开始时间"))
    window_end = models.DateTimeField(gettext_lazy("窗口结束时间"), db_index=True)
    status = models.CharField(
        gettext_lazy("状态"),
        choices=ConvergeBucketStatus.choices,
        max_length=16,
        default=ConvergeBucketStatus.ACTIVE.value,
    )
    # 活跃窗口唯一键（event_type:final_recipient:channel:scene_id）；结束时置 NULL
    active_key = models.CharField(gettext_lazy("活跃窗口唯一键"), max_length=255, null=True, unique=True)
    count = models.IntegerField(gettext_lazy("窗口内消息条数"), default=0)
    updated_at = models.DateTimeField(gettext_lazy("更新时间"), auto_now=True, db_index=True)

    class Meta:
        verbose_name = gettext_lazy("收敛窗口")
        verbose_name_plural = verbose_name
        ordering = ["-id"]


class NoticePlatformTemplate(OperateRecordModel):
    """
    平台通知模板（7 类型 × 4 渠道）

    一行一格；只存用户覆盖行，内置模板放代码常量（无行 = 使用内置，恢复内置 = 删除覆盖行）。
    企微群渠道复用 rtx 模板，不单独建行。
    """

    id = models.BigAutoField(gettext_lazy("ID"), primary_key=True, auto_created=True, serialize=False)
    template_type = models.CharField(gettext_lazy("模板类型"), choices=TemplateType.choices, max_length=32)
    channel = models.CharField(gettext_lazy("渠道"), choices=TemplateChannel.choices, max_length=16)
    title = models.TextField(gettext_lazy("模板标题"), null=True, blank=True)
    body = models.TextField(gettext_lazy("模板正文"))

    class Meta:
        verbose_name = gettext_lazy("平台通知模板")
        verbose_name_plural = verbose_name
        ordering = ["-id"]
        unique_together = [["template_type", "channel"]]
