# -*- coding: utf-8 -*-
# flake8: noqa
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

# 由 docs/通知模板.md 清洗后的 7 类业务/收敛模板 × 4 渠道内置模板
BUILTIN_TEMPLATES = {
    "risk_process": {
        "rtx": {
            "title": "",
            "body": "**【{{risk.status}}】{{risk.title}}**\n> <font color=\"comment\">风险ID：</font>{{risk.id}}\n> <font color=\"comment\">风险等级：</font>{{risk.level}}\n> <font color=\"comment\">风险命中策略：</font>{{risk.strategy}}\n> <font color=\"comment\">所属场景：</font>{{risk.scene}}\n> <font color=\"comment\">当前处理人：</font>{{risk.processors}}\n> <font color=\"comment\">责任人：</font>{{risk.responsible}}\n> <font color=\"comment\">首次发现时间：</font>{{risk.event_time}}\n> <font color=\"comment\">风险危害：</font>{{risk.hazard}}\n> <font color=\"comment\">处理指引：</font>{{risk.guidance}}\n\n请尽快处理该风险，以降低风险可能造成的损失\n\n[查看风险单详情]({{risk.url}})",
        },
        "mail": {
            "title": "【蓝鲸审计中心】风险待处理：{{risk.title}}",
            "body": "<h2>{{risk.title}}</h2><p>请尽快处理该风险，以降低风险可能造成的损失</p><h3>风险信息</h3><ul><li><p>风险ID：{{risk.id}}</p></li><li><p>风险等级：{{risk.level}}</p></li><li><p>处理状态：{{risk.status}}</p></li><li><p>风险命中策略：{{risk.strategy}}</p></li><li><p>所属场景：{{risk.scene}}</p></li><li><p>当前处理人：{{risk.processors}}</p></li><li><p>责任人：{{risk.responsible}}</p></li><li><p>首次发现时间：{{risk.event_time}}</p></li><li><p>风险描述：{{risk.description}}</p></li></ul><h3>风险危害</h3><p>{{ risk.hazard | default('请登录审计中心查看详情') }}</p><h3>处理指引</h3><p>{{ risk.guidance | default('请登录审计中心查看详情') }}</p><p><a target=\"_blank\" rel=\"noopener noreferrer\" href=\"{{risk.url}}\">查看风险单详情</a></p><hr><p>本邮件由蓝鲸审计中心自动发送，请勿直接回复。</p>",
        },
        "sms": {"title": "【蓝鲸审计中心】", "body": "【蓝鲸审计中心】您有一条风险标题为：{{risk.title}}的审计风险待处理，请尽快处理 {{risk.url}}"},
        "voice": {"title": "", "body": "蓝鲸审计中心提醒您，您有一条风险标题为：{{risk.title}}的审计风险待处理，请尽快处理。"},
    },
    "confirm": {
        "rtx": {
            "title": "",
            "body": "**【{{risk.status}}】{{risk.title}}**\n> <font color=\"comment\">风险ID：</font>{{risk.id}}\n> <font color=\"comment\">风险等级：</font>{{risk.level}}\n> <font color=\"comment\">风险命中策略：</font>{{risk.strategy}}\n> <font color=\"comment\">所属场景：</font>{{risk.scene}}\n> <font color=\"comment\">当前处理人：</font>{{risk.processors}}\n> <font color=\"comment\">责任人：</font>{{risk.responsible}}\n> <font color=\"comment\">首次发现时间：</font>{{risk.event_time}}\n> <font color=\"comment\">确认人：</font>{{risk.confirmers}}\n> <font color=\"comment\">风险危害：</font>{{risk.hazard}}\n> <font color=\"comment\">处理指引：</font>{{risk.guidance}}\n\n该风险单已进入待确认，请确认是否为真实风险。确认通过后将分派给处理人。\n\n[查看风险单详情]({{risk.url}})​",
        },
        "mail": {
            "title": "【蓝鲸审计中心】风险待确认：{{risk.title}}",
            "body": "<h2>{{risk.title}}</h2><p>该风险单已进入待确认，请确认是否为真实风险。确认通过后将分派给处理人。</p><h3>风险信息</h3><ul><li><p>风险ID：{{risk.id}}</p></li><li><p>风险等级：{{risk.level}}</p></li><li><p>处理状态：{{risk.status}}</p></li><li><p>风险命中策略：{{risk.strategy}}</p></li><li><p>所属场景：{{risk.scene}}</p></li><li><p>当前处理人：{{risk.processors}}</p></li><li><p>责任人：{{risk.responsible}}</p></li><li><p>首次发现时间：{{risk.event_time}}</p></li><li><p>风险描述：{{risk.description}}</p></li><li><p>确认人：{{risk.confirmers}}</p></li></ul><h3>风险危害</h3><p>{{ risk.hazard | default('请登录审计中心查看详情') }}</p><h3>处理指引</h3><p>{{ risk.guidance | default('请登录审计中心查看详情') }}</p><p><a target=\"_blank\" rel=\"noopener noreferrer\" href=\"{{risk.url}}\">查看风险单详情</a></p><hr><p>本邮件由蓝鲸审计中心自动发送，请勿直接回复。</p>",
        },
        "sms": {"title": "【蓝鲸审计中心】", "body": "【蓝鲸审计中心】您有一条风险标题为：{{risk.title}}的审计风险待确认，请尽快确认 {{risk.url}}"},
        "voice": {"title": "", "body": "蓝鲸审计中心提醒您，您有一条风险标题为：{{risk.title}}的审计风险待确认，请尽快处理。"},
    },
    "overdue": {
        "rtx": {
            "title": "",
            "body": "**【风险处理超时催单】{{risk.title}}**\n> <font color=\"comment\">风险ID：</font>{{risk.id}}\n> <font color=\"comment\">风险等级：</font>{{risk.level}}\n> <font color=\"comment\">处理状态：</font>{{risk.status}}\n> <font color=\"comment\">所属场景：</font>{{risk.scene}}\n> <font color=\"comment\">当前处理人：</font>{{risk.processors}}\n> <font color=\"comment\">完成时限：</font>{{deadline.limit}}\n> <font color=\"comment\">已超时时长：</font>{{deadline.overdue}}\n> <font color=\"comment\">本次催单：</font>第{{deadline.reminder_count}}次\n\n该风险已超过完成时限，请尽快处理。\n{{deadline.escalation_notice}}\n\n[查看并处理风险]({{risk.url}})",
        },
        "mail": {
            "title": "【蓝鲸审计中心】风险处理超时催单：{{risk.title}}",
            "body": "<h2>{{risk.title}}</h2><p>该风险已超过完成时限，请尽快处理。</p><p>{{deadline.escalation_notice}}</p><h3>超时信息</h3><ul><li><p>风险ID：{{risk.id}}</p></li><li><p>风险等级：{{risk.level}}</p></li><li><p>处理状态：{{risk.status}}</p></li><li><p>所属场景：{{risk.scene}}</p></li><li><p>当前处理人：{{risk.processors}}</p></li><li><p>完成时限：{{deadline.limit}}</p></li><li><p>已超时时长：{{deadline.overdue}}</p></li><li><p>本次催单：第{{deadline.reminder_count}}次</p></li></ul><p><a target=\"_blank\" rel=\"noopener noreferrer\" href=\"{{risk.url}}\">查看并处理风险</a></p><hr><p>本邮件由蓝鲸审计中心自动发送，请勿直接回复。</p>",
        },
        "sms": {
            "title": "【蓝鲸审计中心】",
            "body": "【蓝鲸审计中心】风险{{risk.id}}已超时{{deadline.overdue}}，本次为第{{deadline.reminder_count}}次催单，请尽快处理\n{{deadline.escalation_notice}}\n{{risk.url}}",
        },
        "voice": {"title": "", "body": "蓝鲸审计中心提醒您，风险{{risk.title}}已超过完成时限，请尽快处理。\n{{deadline.escalation_notice}}"},
    },
    "escalate": {
        "rtx": {
            "title": "",
            "body": "**【风险升级通知】{{risk.title}}**\n> <font color=\"comment\">风险ID：</font>{{risk.id}}\n> <font color=\"comment\">风险等级：</font>{{risk.level}}\n> <font color=\"comment\">处理状态：</font>{{risk.status}}\n> <font color=\"comment\">所属场景：</font>{{risk.scene}}\n> <font color=\"comment\">当前处理人：</font>{{risk.processors}}\n> <font color=\"comment\">完成时限：</font>{{deadline.limit}}\n> <font color=\"comment\">已超时时长：</font>{{deadline.overdue}}\n\n该风险处理超时后仍未完成，请关注并推动 {{risk.processors}} 处理。\n\n[查看风险单详情]({{risk.url}})",
        },
        "mail": {
            "title": "【蓝鲸审计中心】风险升级通知：{{risk.title}}",
            "body": "<h2>{{risk.title}}</h2><p>该风险处理超时后仍未完成，请关注并推动 {{risk.processors}} 处理。</p><h3>升级信息</h3><ul><li><p>风险ID：{{risk.id}}</p></li><li><p>风险等级：{{risk.level}}</p></li><li><p>处理状态：{{risk.status}}</p></li><li><p>所属场景：{{risk.scene}}</p></li><li><p>当前处理人：{{risk.processors}}</p></li><li><p>完成时限：{{deadline.limit}}</p></li><li><p>已超时时长：{{deadline.overdue}}</p></li></ul><p><a target=\"_blank\" rel=\"noopener noreferrer\" href=\"{{risk.url}}\">查看风险单详情</a></p><hr><p>本邮件由蓝鲸审计中心自动发送，请勿直接回复。</p>",
        },
        "sms": {
            "title": "【蓝鲸审计中心】",
            "body": "【蓝鲸审计中心】风险{{risk.id}}已超时{{deadline.overdue}}，请关注并推动 {{risk.processors}} 处理 {{risk.url}}",
        },
        "voice": {"title": "", "body": "蓝鲸审计中心提醒您，风险{{risk.title}}已超时并升级，请关注并推动 {{risk.processors}} 处理。"},
    },
    "close_misreport": {
        "rtx": {"title": "", "body": "蓝鲸审计中心提醒您，您有一条风险标题为：{{risk.title}}的审计风险已关闭或标记误报"},
        "mail": {
            "title": "蓝鲸审计中心提醒您，您有一条风险标题为：{{risk.title}}的审计风险已关闭或标记误报",
            "body": "<h2>{{risk.title}}</h2><p>该风险单已关闭或标记误报。</p><h3>风险信息</h3><ul><li><p>风险ID：{{risk.id}}</p></li><li><p>风险等级：{{risk.level}}</p></li><li><p>处理状态：{{risk.status}}</p></li><li><p>风险命中策略：{{risk.strategy}}</p></li><li><p>所属场景：{{risk.scene}}</p></li><li><p>当前处理人：{{risk.processors}}</p></li><li><p>责任人：{{risk.responsible}}</p></li><li><p>风险描述：{{risk.description}}</p></li><li><p>风险标记：{{risk.risk_label}}</p></li><li><p>首次发现时间：{{risk.event_time}}</p></li><li><p>最后一次处理时间：{{risk.last_operate_time}}</p></li></ul><p><a target=\"_blank\" rel=\"noopener noreferrer\" href=\"{{risk.url}}\">查看风险单详情</a></p><hr><p>本邮件由蓝鲸审计中心自动发送，请勿直接回复。</p>",
        },
        "sms": {"title": "【蓝鲸审计中心】", "body": "【蓝鲸审计中心】您有一条风险标题为：{{risk.title}}的审计风险已关闭或标记误报 {{risk.url}}"},
        "voice": {"title": "", "body": "蓝鲸审计中心提醒您，您有一条风险标题为：{{risk.title}}的审计风险已关闭或标记误报"},
    },
    "package_failed": {
        "rtx": {
            "title": "",
            "body": "**【{{risk.status}}】{{risk.title}}**\n> <font color=\"comment\">风险ID：</font>{{risk.id}}\n> <font color=\"comment\">风险等级：</font>{{risk.level}}\n> <font color=\"comment\">风险命中策略：</font>{{risk.strategy}}\n> <font color=\"comment\">所属场景：</font>{{risk.scene}}\n> <font color=\"comment\">当前处理人：</font>{{risk.processors}}\n> <font color=\"comment\">责任人：</font>{{risk.responsible}}\n> <font color=\"comment\">首次发现时间：</font>{{risk.event_time}}\n> <font color=\"comment\">最后一次处理时间：</font>{{risk.last_operate_time}}\n> <font color=\"comment\">处理规则：</font>{{risk.rule}}\n\n该风险单的处理套餐执行失败，请人工处理。\n\n[查看风险单详情]({{risk.url}})",
        },
        "mail": {
            "title": "【蓝鲸审计中心】处理套餐执行失败：{{risk.title}}",
            "body": "<h2>{{risk.title}}</h2><p>该风险单的处理套餐执行失败，请人工处理。</p><h3>风险信息</h3><ul><li><p>风险ID：{{risk.id}}</p></li><li><p>风险等级：{{risk.level}}</p></li><li><p>处理状态：{{risk.status}}</p></li><li><p>风险命中策略：{{risk.strategy}}</p></li><li><p>所属场景：{{risk.scene}}</p></li><li><p>当前处理人：{{risk.processors}}</p></li><li><p>责任人：{{risk.responsible}}</p></li><li><p>首次发现时间：{{risk.event_time}}</p></li><li><p>最后一次处理时间：{{risk.last_operate_time}}</p></li><li><p>处理规则：{{risk.rule}}</p></li></ul><p><a target=\"_blank\" rel=\"noopener noreferrer\" href=\"{{risk.url}}\">查看风险单详情</a></p><hr><p>本邮件由蓝鲸审计中心自动发送，请勿直接回复。</p>",
        },
        "sms": {"title": "【蓝鲸审计中心】", "body": "【蓝鲸审计中心】您有一条风险标题为：{{risk.title}}的审计风险处理套餐执行失败，请人工处理 {{risk.url}}"},
        "voice": {"title": "", "body": "蓝鲸审计中心提醒您，您有一条风险标题为：{{risk.title}}的审计风险处理套餐执行失败，请人工处理。"},
    },
    "convergence": {
        "rtx": {
            "title": "",
            "body": "**【消息收敛通知】{{convergence.event_type}}（{{convergence.count}}条）**\n> <font color=\"comment\">场景空间：</font>{{convergence.scene}}\n> <font color=\"comment\">收敛规则：</font>{{convergence.rule_name}}\n> <font color=\"comment\">收敛窗口：</font>{{convergence.window}}\n> <font color=\"comment\">统计时段：</font>{{convergence.start_time}} 至 {{convergence.end_time}}\n\n**消息摘要**\n{{convergence.item_list}}\n\n[查看全部消息]({{convergence.url}})",
        },
        "mail": {
            "title": "【蓝鲸审计中心】{{convergence.event_type}}汇总（{{convergence.count}}条）",
            "body": "<h2>消息收敛通知</h2><p>在 {{convergence.window}} 内共收到 {{convergence.count}} 条同类消息，已为您合并展示。</p><h3>收敛信息</h3><ul><li><p>通知类型：{{convergence.event_type}}</p></li><li><p>场景空间：{{convergence.scene}}</p></li><li><p>收敛规则：{{convergence.rule_name}}</p></li><li><p>统计时段：{{convergence.start_time}} 至 {{convergence.end_time}}</p></li></ul><h3>消息摘要</h3><p>{{convergence.item_list}}</p><p><a target=\"_blank\" rel=\"noopener noreferrer\" href=\"{{convergence.url}}\">查看全部消息</a></p><hr><p>本邮件由蓝鲸审计中心自动发送，请勿直接回复。</p>",
        },
        "sms": {
            "title": "【蓝鲸审计中心】",
            "body": "【蓝鲸审计中心】{{convergence.scene}}在{{convergence.window}}内产生{{convergence.count}}条{{convergence.event_type}}，已合并发送，请查看 {{convergence.url}}",
        },
        "voice": {
            "title": "",
            "body": "蓝鲸审计中心提醒您，{{convergence.scene}}在{{convergence.window}}内产生{{convergence.count}}条{{convergence.event_type}}，请登录审计中心查看。",
        },
    },
}
