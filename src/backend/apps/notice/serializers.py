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

import re
from typing import List

from blueapps.utils.request_provider import get_local_request
from django.core.exceptions import ValidationError as DjangoValidationError
from django.utils.translation import gettext, gettext_lazy
from rest_framework import serializers

from apps.meta.constants import OrderTypeChoices
from apps.meta.models import GlobalMetaConfig
from apps.notice.constants import (
    ADMIN_NOTICE_GROUP_ID,
    NOTICE_GROUP_NAME_REGEX,
    NOTICE_WHITELIST_USER_KEY,
    PERSONAL_NOTICE_CHANNELS,
    WEIXIN_UNAVAILABLE_MESSAGE,
    EventType,
    MemberType,
    MsgType,
    TemplateChannel,
    TemplateType,
    WecomGroupMode,
    get_supported_msg_types,
)
from apps.notice.exceptions import NoticeGroupNameDuplicate
from apps.notice.feature import is_external_email_enabled, is_wecom_group_enabled
from apps.notice.models import NoticeGroup, NoticeLogV2
from apps.notice.utils import (
    MASK_VALUE,
    decrypt_bot_key,
    encrypt_bot_key,
    get_group_references,
    is_official_bot_key,
    normalize_group_member,
)
from apps.permission.handlers.actions import ActionEnum
from apps.permission.handlers.resource_types import ResourceEnum
from apps.permission.handlers.service import PermissionService
from core.serializers import ChoiceListSerializer


class GetMsgTypeResponseSerializer(serializers.Serializer):
    """
    获取通知类型
    """

    id = serializers.CharField(label=gettext_lazy("ID"))
    name = serializers.CharField(label=gettext_lazy("名称"))
    icon = serializers.CharField(label=gettext_lazy("Icon"))

    class Meta:
        ref_name = "notice.serializers.GetMsgTypeResponseSerializer"

    def to_internal_value(self, data: dict) -> dict:
        # v1 接口返回 name（旧 ESB 返回 label），两者均兼容
        return super().to_internal_value(
            {"id": data.get("type"), "name": data.get("label") or data.get("name"), "icon": data.get("icon")}
        )


def _can_view_wecom_secret(instance: NoticeGroup) -> bool:
    """仅平台管理员或该通知组编辑权限用户可查看完整 bot_key。"""
    try:
        request = get_local_request()
        if not request:
            return False
        cache = getattr(request, "_notice_group_secret_permission", None)
        if cache is None:
            cache = {}
            setattr(request, "_notice_group_secret_permission", cache)
        if "platform_admin" not in cache:
            cache["platform_admin"] = PermissionService(request=request).has_action_any_permission(
                ActionEnum.MANAGE_PLATFORM
            )
        if cache["platform_admin"]:
            return True
        group_id = str(instance.group_id)
        if group_id not in cache:
            cache[group_id] = PermissionService(request=request).is_allowed(
                ActionEnum.EDIT_NOTICE_GROUP_V2,
                resources=[ResourceEnum.NOTICE_GROUP.create_instance(group_id)],
                raise_exception=False,
            )
        return cache[group_id]
    except Exception:
        return False


class GroupMemberField(serializers.Field):
    """兼容旧字符串成员，并统一转为 {type, value} 后落库。"""

    def to_internal_value(self, data):
        try:
            return normalize_group_member(data)
        except DjangoValidationError as error:
            raise serializers.ValidationError(getattr(error, "messages", [str(error)]))

    def to_representation(self, value):
        return normalize_group_member(value)


class NoticeGroupInfoSerializer(serializers.ModelSerializer):
    """
    通知组信息
    """

    group_member = serializers.ListField(child=GroupMemberField(), required=False)
    created_at = serializers.DateTimeField(format="%Y-%m-%d %H:%M:%S", read_only=True, allow_null=True)
    updated_at = serializers.DateTimeField(format="%Y-%m-%d %H:%M:%S", read_only=True, allow_null=True)

    class Meta:
        model = NoticeGroup
        fields = "__all__"

    def to_representation(self, instance):
        data = super().to_representation(instance)
        can_view_secret = _can_view_wecom_secret(instance)
        groups = data.get("wecom_groups")
        if isinstance(groups, list):
            for item in groups:
                if isinstance(item, dict) and item.get("bot_key"):
                    decrypted = decrypt_bot_key(item["bot_key"])
                    item["use_default_bot_key"] = is_official_bot_key(decrypted)
                    item["bot_key"] = decrypted if can_view_secret else MASK_VALUE
                else:
                    item["use_default_bot_key"] = False
        return data


class ListNoticeGroupRequestSerializer(serializers.Serializer):
    """
    通知组列表
    """

    scene_id = serializers.IntegerField(
        label=gettext_lazy("场景ID"), required=False, allow_null=True, help_text="按场景过滤通知组，不传时返回全部通知组"
    )
    keyword = serializers.CharField(label=gettext_lazy("关键字"), required=False)
    group_id = serializers.IntegerField(label=gettext_lazy("通知组ID"), required=False)
    group_name = serializers.CharField(label=gettext_lazy("通知组名称"), required=False)
    member = serializers.CharField(label=gettext_lazy("成员"), required=False)
    notice_config = serializers.CharField(label=gettext_lazy("通知渠道"), required=False)
    strategy_id = serializers.IntegerField(label=gettext_lazy("引用策略ID"), required=False)
    updated_by = serializers.CharField(label=gettext_lazy("更新人"), required=False)
    order_field = serializers.CharField(label=gettext_lazy("排序字段"), required=False)
    order_type = serializers.CharField(label=gettext_lazy("排序方式"), required=False)

    def validate(self, attrs: dict) -> dict:
        data = super().validate(attrs)
        order_type = data.pop("order_type", None)
        if data.get("order_field") and order_type == OrderTypeChoices.DESC.value:
            data["order_field"] = f"-{data['order_field']}"
        return data


class ListNoticeGroupResponseSerializer(NoticeGroupInfoSerializer):
    """
    通知组列表
    """

    reference_count = serializers.SerializerMethodField(label=gettext_lazy("引用数"))
    references = serializers.SerializerMethodField(label=gettext_lazy("引用策略"))

    def get_references(self, instance) -> list:
        # 列表场景由 ListNoticeGroup.attach_references 预加载到实例属性；详情等单组入口回退单查。
        if hasattr(instance, "references"):
            return instance.references
        return get_group_references(instance.group_id)

    def get_reference_count(self, instance) -> int:
        if hasattr(instance, "reference_count"):
            return instance.reference_count
        return len(self.get_references(instance))


class ListAllNoticeGroupResponseSerializer(serializers.Serializer):
    """
    通知组精简列表（供策略选择）
    """

    id = serializers.IntegerField(label=gettext_lazy("通知组ID"), source="group_id")
    name = serializers.CharField(label=gettext_lazy("通知组名称"), source="group_name")
    is_system = serializers.BooleanField(label=gettext_lazy("是否系统组"))
    notice_config = serializers.JSONField(label=gettext_lazy("通知配置"))


class ListAllNoticeGroupRequestSerializer(serializers.Serializer):
    """通知组 all 列表（按场景过滤）"""

    scene_id = serializers.IntegerField(
        label=gettext_lazy("场景ID"), required=False, allow_null=True, help_text="按场景过滤通知组，不传时返回全部通知组"
    )
    exclude_email_only = serializers.BooleanField(
        label=gettext_lazy("排除纯邮箱组"),
        required=False,
        default=False,
        help_text="处理人/关注人/确认人选组时传 true，过滤掉仅含邮箱成员的通知组；时限升级等纯通知场景不传",
    )


class RetrieveNoticeGroupRequestSerializer(serializers.Serializer):
    """
    通知组详情
    """

    group_id = serializers.IntegerField(label=gettext_lazy("通知组ID"))


class ListReferencedStrategiesRequestSerializer(serializers.Serializer):
    """通知组列表「引用策略」筛选的下拉候选"""

    scene_id = serializers.IntegerField(
        label=gettext_lazy("场景ID"),
        required=False,
        allow_null=True,
        help_text="按场景过滤候选策略，不传时返回全部引用了通知组的策略（平台管理视角）",
    )


class ReferencedStrategyOptionSerializer(serializers.Serializer):
    """引用策略候选项（与 ListAllNoticeGroupResponseSerializer 的 id/name 约定一致）"""

    id = serializers.IntegerField(label=gettext_lazy("策略ID"))
    name = serializers.CharField(label=gettext_lazy("策略名称"))


class RetrieveNoticeGroupResponseSerializer(NoticeGroupInfoSerializer):
    """
    通知组详情
    """

    reference_count = serializers.IntegerField(label=gettext_lazy("引用数"), required=False, default=0)


class NoticeConfigSerializer(serializers.Serializer):
    """
    通知配置
    """

    msg_type = serializers.CharField(label=gettext_lazy("通知方式"))

    def validate_msg_type(self, value):
        """保存时允许个人渠道及企业微信群渠道声明，拒绝已退出/非法渠道。"""
        if value == MsgType.WEIXIN.value and value not in get_supported_msg_types():
            raise serializers.ValidationError(WEIXIN_UNAVAILABLE_MESSAGE)
        allowed = set(PERSONAL_NOTICE_CHANNELS) | {MsgType.WECOM_GROUP.value}
        if value == MsgType.WEIXIN.value:
            allowed.add(MsgType.WEIXIN.value)
        if value not in allowed:
            raise serializers.ValidationError(gettext("不支持的通知方式"))
        return value


class WecomGroupSerializer(serializers.Serializer):
    """
    企业微信群绑定项

    mode 取值见 WecomGroupMode，当前仅支持 bind（绑定已有群）。
    create（一键拉群）仅为占位枚举，暂不实现，保存时直接拒绝。
    """

    mode = serializers.ChoiceField(
        label=gettext_lazy("绑定模式"),
        choices=WecomGroupMode.choices,
        default=WecomGroupMode.BIND.value,
        required=False,
    )
    chat_id = serializers.CharField(label=gettext_lazy("群会话ID"), required=False, allow_blank=True, default="")
    name = serializers.CharField(label=gettext_lazy("群名称"), required=False, allow_blank=True, default="")
    bot_key = serializers.CharField(
        label=gettext_lazy("机器人Key"), required=False, allow_blank=True, allow_null=True, default=""
    )
    last_error = serializers.CharField(label=gettext_lazy("最近发送失败信息"), required=False, allow_blank=True, default="")

    def validate(self, attrs: dict) -> dict:
        data = super().validate(attrs)
        mode = data.get("mode") or WecomGroupMode.BIND.value
        data["mode"] = mode
        if mode == WecomGroupMode.CREATE.value:
            raise serializers.ValidationError({"mode": gettext("一键拉群暂不支持")})
        if not data.get("chat_id"):
            raise serializers.ValidationError({"chat_id": gettext("绑定已有群时群会话ID不能为空")})
        if data.get("bot_key"):
            data["bot_key"] = encrypt_bot_key(data["bot_key"])
        return data


class EditNoticeGroupSerializer(serializers.ModelSerializer):
    """
    创建/编辑通知组
    """

    group_name = serializers.CharField(label=gettext_lazy("通知组名称"))
    group_member = serializers.ListField(label=gettext_lazy("通知组成员"), child=GroupMemberField())
    notice_config = NoticeConfigSerializer(label=gettext_lazy("通知配置"), many=True)
    wecom_groups = WecomGroupSerializer(label=gettext_lazy("群聊绑定"), many=True, required=False)

    class Meta:
        model = NoticeGroup
        fields = ["group_id", "group_name", "group_member", "notice_config", "description", "wecom_groups"]

    def validate_group_name(self, group_name: str) -> str:
        match = re.search(NOTICE_GROUP_NAME_REGEX, group_name)
        if match is not None:
            raise serializers.ValidationError(gettext("通知组名称不能包含特殊字符 %s") % match.group())
        return group_name

    def validate_wecom_groups(self, value):
        if value and not is_wecom_group_enabled():
            raise serializers.ValidationError(gettext("企业微信群通知未启用"))
        return value

    def validate(self, attrs: dict) -> dict:
        data = super().validate(attrs)
        group_member = data.get("group_member") or []
        notice_config = data.get("notice_config") or []
        wecom_groups = data.get("wecom_groups") or []
        channels = {item.get("msg_type") for item in notice_config if isinstance(item, dict)}
        wecom_channel = MsgType.WECOM_GROUP.value
        personal_channels = channels - {wecom_channel}

        # 企业微信群渠道声明或群绑定任一出现，均需开关开启
        if (wecom_groups or wecom_channel in channels) and not is_wecom_group_enabled():
            raise serializers.ValidationError({"wecom_groups": gettext("企业微信群通知未启用")})

        # 含邮箱成员：外部邮箱受开关约束，关闭时拒绝保存（投递阶段会静默过滤邮箱成员导致空批次）；
        # 邮箱仅支持邮件渠道，不能声明其他渠道或绑定企微群。
        has_email = any(member.get("type") == MemberType.EMAIL.value for member in group_member)
        if has_email:
            if not is_external_email_enabled():
                raise serializers.ValidationError({"group_member": gettext("外部邮箱通知未启用，不能添加外部邮箱成员")})
            if personal_channels != {MsgType.MAIL.value} or wecom_channel in channels or wecom_groups:
                raise serializers.ValidationError({"notice_config": gettext("包含邮箱成员时通知渠道只能选择邮件")})
            return data

        # 声明了企业微信群渠道时须提供群绑定，避免空渠道声明
        if wecom_channel in channels and not wecom_groups:
            raise serializers.ValidationError({"wecom_groups": gettext("请至少绑定一个企业微信群")})
        # 绑定了群但未声明企业微信群渠道时，补上渠道声明
        if wecom_groups and wecom_channel not in channels:
            notice_config.append({"msg_type": wecom_channel})
            data["notice_config"] = notice_config
            channels.add(wecom_channel)
            personal_channels = channels - {wecom_channel}

        if not group_member:
            # 无成员：仅支持企业微信群通知，不能配置个人渠道且必须绑定群
            if personal_channels or not wecom_groups:
                raise serializers.ValidationError({"notice_config": gettext("无成员时仅支持企业微信群通知")})
        elif not channels:
            raise serializers.ValidationError({"notice_config": gettext("通知渠道不能为空")})
        return data


class CreateNoticeGroupRequestSerializer(EditNoticeGroupSerializer):
    """
    创建通知组
    """

    scene_id = serializers.IntegerField(
        label=gettext_lazy("场景ID"), required=True, help_text="场景ID，用于创建 ResourceBinding，不存入模型"
    )

    class Meta(EditNoticeGroupSerializer.Meta):
        fields = EditNoticeGroupSerializer.Meta.fields + ["scene_id"]

    def validate(self, attrs: dict) -> dict:
        data = super().validate(attrs)
        if NoticeGroup.objects.filter(group_name=data["group_name"]).exists():
            raise NoticeGroupNameDuplicate()
        return data


class CreateNoticeGroupResponseSerializer(NoticeGroupInfoSerializer):
    """
    创建通知组
    """

    ...


class UpdateNoticeGroupRequestSerializer(EditNoticeGroupSerializer):
    """
    更新通知组
    """

    group_id = serializers.IntegerField(label=gettext_lazy("通知组ID"))

    def validate(self, attrs: dict) -> dict:
        data = super().validate(attrs)
        if NoticeGroup.objects.filter(group_name=data["group_name"]).exclude(group_id=data["group_id"]).exists():
            raise NoticeGroupNameDuplicate()
        return data


class UpdateNoticeGroupResponseSerializer(NoticeGroupInfoSerializer):
    """
    创建通知组
    """

    ...


class DeleteNoticeGroupRequestSerializer(serializers.Serializer):
    """
    删除通知组
    """

    group_id = serializers.IntegerField(label=gettext_lazy("通知组ID"))

    class Meta:
        ref_name = "notice.serializers.DeleteNoticeGroupRequestSerializer"

    def validate_group_id(self, group_id: int) -> int:
        if group_id == ADMIN_NOTICE_GROUP_ID:
            raise serializers.ValidationError(gettext("内置通知组禁止删除"))
        return group_id


class SendNoticeSerializer(serializers.ModelSerializer):
    """
    发送消息
    """

    msg_type = serializers.ListField(label=gettext_lazy("消息类型"), child=serializers.CharField())
    receivers = serializers.ListField(label=gettext_lazy("接收人"), child=serializers.CharField())

    class Meta:
        model = NoticeLogV2
        fields = ["relate_type", "relate_id", "agg_key", "msg_type", "receivers", "title", "content"]

    def validate_receivers(self, receivers: List[str]) -> List[str]:
        whitelist_users = GlobalMetaConfig.get(NOTICE_WHITELIST_USER_KEY, default=[])
        if not whitelist_users:
            return receivers
        return [u for u in receivers if u in whitelist_users]


class GetNoticeCommonResponseSerializer(serializers.Serializer):
    """
    Get Notice Common
    """

    member_role = ChoiceListSerializer(label=gettext_lazy("Member Role"), many=True)


class ListPlatformTemplatesRequestSerializer(serializers.Serializer):
    template_type = serializers.ChoiceField(label=gettext_lazy("模板类型"), choices=TemplateType.choices, required=False)
    channel = serializers.ChoiceField(label=gettext_lazy("模板渠道"), choices=TemplateChannel.choices, required=False)


class PlatformTemplateItemSerializer(serializers.Serializer):
    template_type = serializers.ChoiceField(label=gettext_lazy("模板类型"), choices=TemplateType.choices)
    channel = serializers.ChoiceField(label=gettext_lazy("模板渠道"), choices=TemplateChannel.choices)
    title = serializers.CharField(label=gettext_lazy("模板标题"), allow_blank=True)
    body = serializers.CharField(label=gettext_lazy("模板正文"), allow_blank=True)
    source = serializers.ChoiceField(label=gettext_lazy("模板来源"), choices=("builtin", "platform"))
    updated_by = serializers.CharField(label=gettext_lazy("最近更新人"), allow_blank=True, allow_null=True)
    updated_at = serializers.CharField(label=gettext_lazy("最近更新时间"), allow_blank=True, allow_null=True)


class UpdatePlatformTemplateBodySerializer(serializers.Serializer):
    title = serializers.CharField(label=gettext_lazy("模板标题"), required=False, allow_blank=True, allow_null=True)
    body = serializers.CharField(label=gettext_lazy("模板正文"), required=True, allow_blank=True)


class UpdatePlatformTemplateRequestSerializer(UpdatePlatformTemplateBodySerializer):
    template_type = serializers.ChoiceField(label=gettext_lazy("模板类型"), choices=TemplateType.choices)
    channel = serializers.ChoiceField(label=gettext_lazy("模板渠道"), choices=TemplateChannel.choices)


class RestorePlatformTemplateRequestSerializer(serializers.Serializer):
    template_type = serializers.ChoiceField(label=gettext_lazy("模板类型"), choices=TemplateType.choices)
    channel = serializers.ChoiceField(label=gettext_lazy("模板渠道"), choices=TemplateChannel.choices)


class PreviewPlatformTemplateBodySerializer(serializers.Serializer):
    title = serializers.CharField(label=gettext_lazy("模板标题"), required=False, allow_blank=True, allow_null=True)
    body = serializers.CharField(label=gettext_lazy("模板正文"), required=False, allow_blank=True, allow_null=True)
    sample_type = serializers.ChoiceField(
        label=gettext_lazy("样例类型"), choices=("risk", "convergence", "default"), default="default"
    )
    risk_id = serializers.CharField(label=gettext_lazy("风险ID"), required=False, allow_blank=True, allow_null=True)
    strategy_id = serializers.IntegerField(label=gettext_lazy("策略ID"), required=False, allow_null=True)
    scene_id = serializers.IntegerField(
        label=gettext_lazy("场景ID"),
        required=False,
        allow_null=True,
        help_text=gettext_lazy("新建策略未保存时用于校验场景策略创建权限"),
    )
    event_fields = serializers.ListField(
        label=gettext_lazy("事件字段"),
        child=serializers.CharField(allow_blank=False),
        required=False,
        allow_empty=True,
    )


class PreviewPlatformTemplateRequestSerializer(PreviewPlatformTemplateBodySerializer):
    template_type = serializers.ChoiceField(label=gettext_lazy("模板类型"), choices=TemplateType.choices)
    channel = serializers.ChoiceField(label=gettext_lazy("模板渠道"), choices=TemplateChannel.choices)


class PreviewPlatformTemplateResponseSerializer(serializers.Serializer):
    title = serializers.CharField(label=gettext_lazy("渲染标题"), allow_blank=True)
    body = serializers.CharField(label=gettext_lazy("渲染正文"), allow_blank=True)
    missing_variables = serializers.ListField(child=serializers.CharField(), default=list)
    errors = serializers.ListField(child=serializers.CharField(), default=list)
    sample_source = serializers.CharField(label=gettext_lazy("样例来源"))


class TestSendReceiverSerializer(serializers.Serializer):
    type = serializers.ChoiceField(label=gettext_lazy("接收人类型"), choices=MemberType.choices)
    value = serializers.CharField(label=gettext_lazy("接收人值"))


class TestSendWecomGroupSerializer(serializers.Serializer):
    chat_id = serializers.CharField(label=gettext_lazy("群会话ID"))
    bot_key = serializers.CharField(label=gettext_lazy("机器人Key"), required=False, allow_blank=True, default="")


class TestSendPlatformTemplateBodySerializer(PreviewPlatformTemplateBodySerializer):
    receivers = TestSendReceiverSerializer(label=gettext_lazy("测试接收人"), many=True, allow_empty=False, required=False)
    wecom_groups = TestSendWecomGroupSerializer(
        label=gettext_lazy("企业微信群"), many=True, allow_empty=False, required=False
    )


class TestSendPlatformTemplateRequestSerializer(TestSendPlatformTemplateBodySerializer):
    template_type = serializers.ChoiceField(label=gettext_lazy("模板类型"), choices=TemplateType.choices)
    channel = serializers.ChoiceField(
        label=gettext_lazy("模板渠道"),
        choices=list(TemplateChannel.choices) + [(MsgType.WECOM_GROUP.value, MsgType.WECOM_GROUP.label)],
    )

    def validate(self, attrs):
        attrs = super().validate(attrs)
        if attrs.get("channel") == MsgType.WECOM_GROUP.value:
            if not attrs.get("wecom_groups"):
                raise serializers.ValidationError({"wecom_groups": gettext_lazy("请至少填写一个企业微信群")})
        elif not attrs.get("receivers"):
            raise serializers.ValidationError({"receivers": gettext_lazy("请至少填写一个测试接收人")})
        return attrs


class TestSendPlatformTemplateResponseSerializer(serializers.Serializer):
    success = serializers.BooleanField(label=gettext_lazy("是否成功"))
    message = serializers.CharField(label=gettext_lazy("结果信息"), allow_blank=True)
    delivery_id = serializers.IntegerField(label=gettext_lazy("测试发送记录ID"), required=False, allow_null=True)


class ListNotificationTemplateVariablesRequestSerializer(serializers.Serializer):
    template_type = serializers.ChoiceField(
        label=gettext_lazy("模板类型"),
        choices=TemplateType.choices,
        required=False,
        default=TemplateType.RISK_PROCESS.value,
    )
    strategy_id = serializers.IntegerField(label=gettext_lazy("策略ID"), required=False, allow_null=True)
    risk_id = serializers.CharField(label=gettext_lazy("风险ID"), required=False, allow_blank=True, allow_null=True)
    event_fields = serializers.ListField(
        label=gettext_lazy("事件字段"),
        child=serializers.CharField(allow_blank=False),
        required=False,
        allow_empty=True,
    )


class NotificationTemplateVariableSerializer(serializers.Serializer):
    group = serializers.ChoiceField(
        label=gettext_lazy("变量分组"),
        choices=("risk", "event", "deadline", "convergence"),
    )
    token = serializers.CharField(label=gettext_lazy("变量标识"))
    label = serializers.CharField(label=gettext_lazy("变量名称"), allow_blank=True)
    description = serializers.CharField(label=gettext_lazy("变量说明"), allow_blank=True)
    sample = serializers.CharField(label=gettext_lazy("示例值"), allow_blank=True)


class NotificationSettingsRuleSerializer(serializers.Serializer):
    id = serializers.IntegerField(label=gettext_lazy("规则ID"), required=False)
    name = serializers.CharField(label=gettext_lazy("规则名称"), max_length=64)
    event_types = serializers.ListField(
        label=gettext_lazy("适用通知类型"),
        child=serializers.ChoiceField(choices=EventType.choices),
        allow_empty=False,
    )
    window_minutes = serializers.IntegerField(label=gettext_lazy("收敛窗口（分钟）"), min_value=1, max_value=60)
    enabled = serializers.BooleanField(label=gettext_lazy("是否启用"), default=True)

    def validate_event_types(self, value):
        if len(value) != len(set(value)):
            raise serializers.ValidationError("event_types 不能重复")
        return value


class UpdateNotificationSettingsRequestSerializer(serializers.Serializer):
    convergence_rules = NotificationSettingsRuleSerializer(label=gettext_lazy("收敛规则"), many=True)


class NotificationSettingsResponseSerializer(serializers.Serializer):
    convergence_rules = NotificationSettingsRuleSerializer(label=gettext_lazy("收敛规则"), many=True)
    updated_by = serializers.CharField(label=gettext_lazy("最近更新人"), allow_blank=True, allow_null=True)
    updated_at = serializers.CharField(label=gettext_lazy("最近更新时间"), allow_blank=True, allow_null=True)
