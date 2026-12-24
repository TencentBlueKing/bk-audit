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

from apps.notice.constants import TemplateType

RISK_BASE_VARIABLES = [
    "risk.title",
    "risk.id",
    "risk.level",
    "risk.status",
    "risk.strategy",
    "risk.scene",
    "risk.processors",
    "risk.responsible",
    "risk.event_time",
    "risk.description",
    "risk.hazard",
    "risk.guidance",
    "risk.url",
]
DEADLINE_VARIABLES = [
    "deadline.limit",
    "deadline.overdue",
    "deadline.reminder_count",
    "deadline.escalation_notice",
]
CONVERGENCE_VARIABLES = [
    "convergence.window",
    "convergence.count",
    "convergence.event_type",
    "convergence.scene",
    "convergence.rule_name",
    "convergence.start_time",
    "convergence.end_time",
    "convergence.item_list",
    "convergence.url",
]

TEMPLATE_TYPE_VARIABLES = {
    TemplateType.RISK_PROCESS.value: set(RISK_BASE_VARIABLES),
    TemplateType.CONFIRM.value: set(RISK_BASE_VARIABLES + ["risk.confirmers"]),
    TemplateType.OVERDUE.value: set(RISK_BASE_VARIABLES + DEADLINE_VARIABLES),
    TemplateType.ESCALATE.value: set(RISK_BASE_VARIABLES + DEADLINE_VARIABLES),
    TemplateType.CLOSE_MISREPORT.value: set(RISK_BASE_VARIABLES + ["risk.risk_label", "risk.last_operate_time"]),
    TemplateType.PACKAGE_FAILED.value: set(RISK_BASE_VARIABLES + ["risk.last_operate_time", "risk.rule"]),
    TemplateType.CONVERGENCE.value: set(CONVERGENCE_VARIABLES),
}

VARIABLE_DEFINITIONS = {
    "risk.title": {"label": "风险标题", "description": "风险单标题", "sample": "示例风险标题"},
    "risk.id": {"label": "风险ID", "description": "风险单ID", "sample": "202612220001"},
    "risk.level": {"label": "风险等级", "description": "风险等级展示值", "sample": "高"},
    "risk.status": {"label": "处理状态", "description": "风险处理状态展示值", "sample": "待处理"},
    "risk.strategy": {"label": "风险命中策略", "description": "命中策略名称", "sample": "示例策略"},
    "risk.scene": {"label": "所属场景", "description": "场景名称", "sample": "示例场景"},
    "risk.processors": {"label": "当前处理人", "description": "当前处理人列表", "sample": "alice,bob"},
    "risk.responsible": {"label": "责任人", "description": "责任人列表", "sample": "alice"},
    "risk.event_time": {
        "label": "首次发现时间",
        "description": "首次发现时间",
        "sample": "2026-12-22 10:00:00",
    },
    "risk.description": {"label": "风险描述", "description": "风险事件描述", "sample": "示例风险描述"},
    "risk.hazard": {"label": "风险危害", "description": "风险危害描述", "sample": "示例风险危害"},
    "risk.guidance": {"label": "处理指引", "description": "风险处理指引", "sample": "示例处理指引"},
    "risk.url": {
        "label": "风险链接",
        "description": "风险单详情链接",
        "sample": "https://example.com/risk/1",
    },
    "risk.confirmers": {"label": "确认人", "description": "风险确认人列表", "sample": "alice"},
    "risk.risk_label": {"label": "风险标记", "description": "风险标记展示值", "sample": "正常"},
    "risk.last_operate_time": {
        "label": "最后处理时间",
        "description": "风险最后一次处理时间",
        "sample": "2026-12-22 11:00:00",
    },
    "risk.rule": {"label": "处理规则", "description": "风险处理规则名称", "sample": "示例处理规则"},
    "deadline.limit": {"label": "完成时限", "description": "完成时限", "sample": "7天"},
    "deadline.overdue": {"label": "已超时时长", "description": "已超时时长", "sample": "1天2小时"},
    "deadline.reminder_count": {"label": "催单次数", "description": "本次催单序号", "sample": "1"},
    "deadline.escalation_notice": {
        "label": "升级提示",
        "description": "升级通知提示文本",
        "sample": "该风险即将升级处理",
    },
    "convergence.window": {"label": "收敛窗口", "description": "收敛窗口时长", "sample": "5分钟"},
    "convergence.count": {"label": "合并数量", "description": "窗口内消息条数", "sample": "3"},
    "convergence.event_type": {
        "label": "原通知类型",
        "description": "原通知类型名称",
        "sample": "风险处理通知",
    },
    "convergence.scene": {"label": "场景空间", "description": "场景名称", "sample": "示例场景"},
    "convergence.rule_name": {"label": "收敛规则", "description": "收敛规则名称", "sample": "默认规则"},
    "convergence.start_time": {
        "label": "开始时间",
        "description": "窗口开始时间",
        "sample": "2026-12-22 10:00:00",
    },
    "convergence.end_time": {
        "label": "结束时间",
        "description": "窗口结束时间",
        "sample": "2026-12-22 10:05:00",
    },
    "convergence.item_list": {
        "label": "消息摘要",
        "description": "合并消息摘要列表",
        "sample": "消息1；消息2；消息3",
    },
    "convergence.url": {
        "label": "查看全部链接",
        "description": "查看全部消息链接",
        "sample": "https://example.com/notice/1",
    },
}

DEFAULT_SAMPLE_CONTEXT = {
    "risk": {
        "title": "示例风险标题",
        "id": "202612220001",
        "level": "高",
        "status": "待处理",
        "strategy": "示例策略",
        "scene": "示例场景",
        "processors": "alice,bob",
        "responsible": "alice",
        "event_time": "2026-12-22 10:00:00",
        "description": "示例风险描述",
        "hazard": "示例风险危害",
        "guidance": "示例处理指引",
        "url": "https://example.com/risk/1",
        "confirmers": "alice",
        "risk_label": "正常",
        "last_operate_time": "2026-12-22 11:00:00",
        "rule": "示例处理规则",
    },
    "deadline": {
        "limit": "7天",
        "overdue": "1天2小时",
        "reminder_count": "1",
        "escalation_notice": "该风险即将升级处理",
    },
    "convergence": {
        "window": "5分钟",
        "count": "3",
        "event_type": "风险处理通知",
        "scene": "示例场景",
        "rule_name": "默认规则",
        "start_time": "2026-12-22 10:00:00",
        "end_time": "2026-12-22 10:05:00",
        "item_list": "消息1；消息2；消息3",
        "url": "https://example.com/notice/1",
    },
}


def get_allowed_variables(template_type: str) -> set:
    return set(TEMPLATE_TYPE_VARIABLES.get(template_type, set()))


def get_variable_definitions(template_type: str) -> list:
    return [
        {"token": token, **VARIABLE_DEFINITIONS.get(token, {"label": token, "description": "", "sample": ""})}
        for token in sorted(get_allowed_variables(template_type))
    ]
