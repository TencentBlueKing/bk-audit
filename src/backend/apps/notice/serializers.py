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

from django.utils.translation import gettext, gettext_lazy
from rest_framework import serializers

from apps.meta.constants import OrderTypeChoices
from apps.meta.models import GlobalMetaConfig
from apps.notice.constants import (
    ADMIN_NOTICE_GROUP_ID,
    NOTICE_GROUP_NAME_REGEX,
    NOTICE_WHITELIST_USER_KEY,
    WEIXIN_UNAVAILABLE_MESSAGE,
    MsgType,
    WecomGroupMode,
    get_supported_msg_types,
)
from apps.notice.exceptions import NoticeGroupNameDuplicate
from apps.notice.models import NoticeGroup, NoticeLogV2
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
        return super().to_internal_value({"id": data.get("type"), "name": data.get("label"), "icon": data.get("icon")})


class NoticeGroupInfoSerializer(serializers.ModelSerializer):
    """
    通知组信息
    """

    class Meta:
        model = NoticeGroup
        fields = "__all__"


class ListNoticeGroupRequestSerializer(serializers.Serializer):
    """
    通知组列表
    """

    scene_id = serializers.IntegerField(
        label=gettext_lazy("场景ID"), required=False, allow_null=True, help_text="按场景过滤通知组，不传时返回全部通知组"
    )
    keyword = serializers.CharField(label=gettext_lazy("关键字"), required=False)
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

    ...


class ListAllNoticeGroupResponseSerializer(serializers.Serializer):
    """
    通知组详情
    """

    id = serializers.IntegerField(label=gettext_lazy("通知组ID"), source="group_id")
    name = serializers.CharField(label=gettext_lazy("通知组名称"), source="group_name")


class ListAllNoticeGroupRequestSerializer(serializers.Serializer):
    """通知组 all 列表（按场景过滤）"""

    scene_id = serializers.IntegerField(
        label=gettext_lazy("场景ID"), required=False, allow_null=True, help_text="按场景过滤通知组，不传时返回全部通知组"
    )


class RetrieveNoticeGroupRequestSerializer(serializers.Serializer):
    """
    通知组详情
    """

    group_id = serializers.IntegerField(label=gettext_lazy("通知组ID"))


class RetrieveNoticeGroupResponseSerializer(NoticeGroupInfoSerializer):
    """
    通知组详情
    """

    ...


class NoticeConfigSerializer(serializers.Serializer):
    """
    通知配置
    """

    msg_type = serializers.CharField(label=gettext_lazy("通知方式"))

    def validate_msg_type(self, value):
        """保存时拒绝已退出渠道，存量详情仍按原配置返回。"""
        if value == MsgType.WEIXIN and value not in get_supported_msg_types():
            raise serializers.ValidationError(WEIXIN_UNAVAILABLE_MESSAGE)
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
        return data


class EditNoticeGroupSerializer(serializers.ModelSerializer):
    """
    创建/编辑通知组
    """

    group_name = serializers.CharField(label=gettext_lazy("通知组名称"))
    group_member = serializers.ListField(
        label=gettext_lazy("通知组成员"), child=serializers.CharField(label=gettext_lazy("RTX"))
    )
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

    member_variable = ChoiceListSerializer(label=gettext_lazy("Member Variable"), many=True)
