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
from typing import Optional

from django.conf import settings
from django.utils.translation import gettext_lazy

from core.choices import TextChoices
from services.web.bkbase.constants import BKBaseVersion

ADMIN_NOTICE_GROUP_ID = 1
ADMIN_NOTICE_GROUP_NAME = gettext_lazy("审计中心管理员")

NOTICE_GROUP_NAME_REGEX = r"[\\\|\/\:\*\<\>\"\?,]+"

NOTICE_LOG_EXPIRED_DAYS = 30

BK_AUDIT_MAIL_DEFAULT_TEMPLATE = "templates/notice/mail.html"

NOTICE_WHITELIST_USER_KEY = "NOTICE_WHITELIST_USER"

NOTICE_AGG_DURATION_KEY = "NOTICE_AGG_DURATION"
DEFAULT_NOTICE_AGG_DURATION = 0  # 默认不聚合

NOTICE_AGG_MAX_NOTICE_KEY = "NOTICE_AGG_MAX_NOTICE"
DEFAULT_NOTICE_AGG_MAX_NOTICE = 0  # 默认不聚合

NOTICE_LAST_AGG_TIME_KEY = "notice:last_agg_time:{relate_type}:{agg_key}"

# 用户组成员角色值（落库为明文，与 0010 迁移保持一致）
ROLE_OPERATOR = "责任人"
ROLE_OPERATOR_LEADER = "责任人上级"
ROLE_SCENE_ADMIN = "场景管理员"
ROLE_SCENE_USER = "场景使用者"
ROLE_SYSTEM_ADMIN = "系统管理员"

# 审计与日志中敏感字段的掩码
SENSITIVE_FIELD_MASK = "******"
SENSITIVE_FIELD_KEYS = ("bot_key", "password", "tof4_token", "webhook_key")


class MsgType(TextChoices):
    """
    通知类型
    """

    WEIXIN = "weixin", gettext_lazy("微信")
    RTX = "rtx", gettext_lazy("企业微信")
    MAIL = "mail", gettext_lazy("邮件")
    VOICE = "voice", gettext_lazy("语音")
    SMS = "sms", gettext_lazy("短信")
    # 企业微信群（复用 rtx 模板；渠道声明写入 notice_config，群绑定在 wecom_groups 单独配置）
    WECOM_GROUP = "wecom_group", gettext_lazy("企业微信群")


class TemplateChannel(TextChoices):
    """平台通知模板渠道（wecom_group 复用 rtx，不单独建模板行）。"""

    RTX = "rtx", gettext_lazy("企业微信")
    MAIL = "mail", gettext_lazy("邮件")
    VOICE = "voice", gettext_lazy("语音")
    SMS = "sms", gettext_lazy("短信")


class NoticeChannel(TextChoices):
    """新链路通知渠道（不含已退出的历史 weixin）。"""

    RTX = "rtx", gettext_lazy("企业微信")
    MAIL = "mail", gettext_lazy("邮件")
    VOICE = "voice", gettext_lazy("语音")
    SMS = "sms", gettext_lazy("短信")
    WECOM_GROUP = "wecom_group", gettext_lazy("企业微信群")


# 个人通知渠道；wecom_group 为群渠道，须配合 wecom_groups 群绑定使用
PERSONAL_NOTICE_CHANNELS = (MsgType.RTX.value, MsgType.MAIL.value, MsgType.SMS.value, MsgType.VOICE.value)


class WecomGroupMode(TextChoices):
    """
    企业微信群绑定模式（wecom_groups[].mode）

    - bind：绑定已有群（当前唯一可用模式）
    - create：一键拉群（仅占位，暂不实现，保存时拒绝）
    """

    BIND = "bind", gettext_lazy("绑定已有群")
    CREATE = "create", gettext_lazy("一键拉群")


class EventType(TextChoices):
    """
    通知事件类型（6 类业务事件）
    """

    RISK_PROCESS = "risk_process", gettext_lazy("风险处理通知")
    CONFIRM = "confirm", gettext_lazy("风险确认通知")
    OVERDUE = "overdue", gettext_lazy("超时催单")
    ESCALATE = "escalate", gettext_lazy("风险升级")
    CLOSE_MISREPORT = "close_misreport", gettext_lazy("关闭/标记误报")
    PACKAGE_FAILED = "package_failed", gettext_lazy("套餐执行失败")


class TemplateType(TextChoices):
    """
    通知模板类型（7 类）
    """

    RISK_PROCESS = EventType.RISK_PROCESS.value, EventType.RISK_PROCESS.label
    CONFIRM = EventType.CONFIRM.value, EventType.CONFIRM.label
    OVERDUE = EventType.OVERDUE.value, EventType.OVERDUE.label
    ESCALATE = EventType.ESCALATE.value, EventType.ESCALATE.label
    CLOSE_MISREPORT = EventType.CLOSE_MISREPORT.value, EventType.CLOSE_MISREPORT.label
    PACKAGE_FAILED = EventType.PACKAGE_FAILED.value, EventType.PACKAGE_FAILED.label
    CONVERGENCE = "convergence", gettext_lazy("消息收敛")

    @classmethod
    def converge_able(cls):
        """可配置进入收敛规则的事件类型（即 6 类业务事件）。"""
        return list(EventType.values)


class MemberType(TextChoices):
    """用户组成员类型（不支持嵌套用户组）。"""

    USER = "user", gettext_lazy("内部用户")
    ROLE = "role", gettext_lazy("内置角色")
    EMAIL = "email", gettext_lazy("邮箱")


class MemberRole(TextChoices):
    """内置角色（group_member[].type=role 时的 value 取值，落库为明文）。"""

    OPERATOR = ROLE_OPERATOR, ROLE_OPERATOR
    OPERATOR_LEADER = ROLE_OPERATOR_LEADER, ROLE_OPERATOR_LEADER
    SCENE_ADMIN = ROLE_SCENE_ADMIN, ROLE_SCENE_ADMIN
    SCENE_USER = ROLE_SCENE_USER, ROLE_SCENE_USER
    SYSTEM_ADMIN = ROLE_SYSTEM_ADMIN, ROLE_SYSTEM_ADMIN


class CloseReason(TextChoices):
    """
    关闭原因（CloseRisk 调用参数/常量，不落库）。

    后两者不发通知、只停计时。
    """

    MANUAL_CLOSE = "manual_close", gettext_lazy("人工关单")
    MISREPORT = "misreport", gettext_lazy("标记误报")
    AUTO_CLOSE = "auto_close", gettext_lazy("套餐成功自动关单")
    WHITELIST_CLOSE = "whitelist_close", gettext_lazy("白名单审批通过关单")

    @classmethod
    def need_notice(cls):
        """需要发送 close_misreport 通知的关闭原因。"""
        return [cls.MANUAL_CLOSE.value, cls.MISREPORT.value]


class ConvergeStatus(TextChoices):
    """收敛状态（NoticeLogV2.converge_status）。"""

    NORMAL = "normal", gettext_lazy("正常")
    HELD = "held", gettext_lazy("收敛窗口暂扣")
    SUMMARY = "summary", gettext_lazy("收敛后的摘要行")


class ConvergeBucketStatus(TextChoices):
    """收敛窗口状态（notice_convergence_bucket.status）。"""

    ACTIVE = "active", gettext_lazy("活跃")
    SENDING = "sending", gettext_lazy("出窗发送中")
    FAILED = "failed", gettext_lazy("失败")


# 收敛窗口关联源通知行 ID 展示上限（仅截断列表，count 保留真实条数）
NOTICE_CONVERGENCE_LOG_ID_LIMIT = 100
# 收敛摘要 item_list 最多展示的原始通知标题条数
NOTICE_CONVERGENCE_ITEM_LIMIT = 20
# 收敛摘要 item_list 总长度上限
NOTICE_CONVERGENCE_ITEM_LIST_MAX_LENGTH = 500
# 收敛窗口 sending 状态超时时间（分钟）
NOTICE_CONVERGENCE_SENDING_TIMEOUT_MINUTES = 5
# 普通通知投递超时时间（分钟）：超过该时长仍未投递（schedule_at 为空）视为投递失败，触发补偿补投
NOTICE_DISPATCH_TIMEOUT_MINUTES = 5


class DeadlineStatus(TextChoices):
    """风险时限实例状态（risk_deadline_instance.status）。"""

    PENDING = "pending", gettext_lazy("待确认/未开始计时")
    ACTIVE = "active", gettext_lazy("计时中")
    STOPPED = "stopped", gettext_lazy("已停止")


WEIXIN_UNAVAILABLE_MESSAGE = gettext_lazy("当前环境不支持微信通知，请移除微信后重新保存")


def get_supported_msg_types():
    """V4退出微信；保留共享渠道定义及V3的发送能力。"""
    if getattr(settings, "BKBASE_API_VERSION", BKBaseVersion.V3) == BKBaseVersion.V4:
        return [value for value in MsgType.values if value != MsgType.WEIXIN]
    return MsgType.values


def get_default_notice_config():
    return [{"msg_type": MsgType.MAIL.value}, {"msg_type": MsgType.RTX.value}]


class RelateType(TextChoices):
    """
    通知关联类型
    """

    RISK = "risk", gettext_lazy("风险")
    ERROR = "error", gettext_lazy("异常")
    LOG_EXPORT = "log_export", gettext_lazy("日志导出")


class MemberVariable(TextChoices):
    """
    成员变量
    """

    OPERATOR = "$OPERATOR", gettext_lazy("责任人")
    OPERATOR_LEADER = "$OPERATOR_LEADER", gettext_lazy("责任人上级")

    @classmethod
    def match(cls, key: str) -> Optional["MemberVariable"]:
        """
        匹配成员变量
        """

        return cls._value2member_map_.get(key)


# 日志导出信息安全声明
LOG_EXPORT_SECURITY_STATEMENT = gettext_lazy(
    """信息安全声明：
    此邮件中包含导出数据，为高敏感数据资产，请遵守法律法规合规使用，如有泄露，承担相应的法律责任。
    如果您不是这封邮件的接收者，请删除邮件，并邮件告知邮件发送方。
    """
)

# BK Audit SaaS 后台模块
BK_AUDIT_SAAS_BACKEND_MODULE = "api"
