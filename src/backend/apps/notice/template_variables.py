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

import json
import re
from typing import Optional

from apps.notice.constants import TemplateType

EVENT_FIELD_IDENTIFIER_PATTERN = r"[^\W\d]\w*"
EVENT_FIELD_IDENTIFIER_RE = re.compile(rf"^{EVENT_FIELD_IDENTIFIER_PATTERN}$")
STRATEGY_EVENT_FIELD_CONFIG_KEYS = (
    "event_data_field_configs",
    "event_evidence_field_configs",
)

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
    "risk.event_end_time",
    "risk.description",
    "risk.hazard",
    "risk.guidance",
    "risk.url",
    "risk.confirmers",
    "risk.risk_label",
    "risk.last_operate_time",
    "risk.rule",
    "risk.tags",
    "risk.risk_type",
    "risk.event_type",
    "risk.followers",
    "risk.notice_users",
]
EVENT_BASE_VARIABLES = [
    "event.raw_event_id",
    "event.operator",
    "event.event_time",
    "event.event_source",
    "event.strategy_id",
    "event.strategy_rule_id",
    "event.event_content",
    "event.event_type",
    "event.event_data",
    "event.event_evidence",
]
RISK_NOTICE_BASE_VARIABLES = RISK_BASE_VARIABLES + EVENT_BASE_VARIABLES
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
    TemplateType.RISK_PROCESS.value: set(RISK_NOTICE_BASE_VARIABLES),
    TemplateType.CONFIRM.value: set(RISK_NOTICE_BASE_VARIABLES),
    TemplateType.OVERDUE.value: set(RISK_NOTICE_BASE_VARIABLES + DEADLINE_VARIABLES),
    TemplateType.ESCALATE.value: set(RISK_NOTICE_BASE_VARIABLES + DEADLINE_VARIABLES),
    TemplateType.CLOSE_MISREPORT.value: set(RISK_NOTICE_BASE_VARIABLES),
    TemplateType.PACKAGE_FAILED.value: set(RISK_NOTICE_BASE_VARIABLES),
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
    "risk.event_end_time": {
        "label": "最后发现时间",
        "description": "最后发现时间",
        "sample": "2026-12-22 10:05:00",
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
    "risk.tags": {"label": "风险标签", "description": "风险所属策略标签", "sample": "示例标签"},
    "risk.risk_type": {"label": "风险类型", "description": "风险类型", "sample": "示例风险类型"},
    "risk.event_type": {"label": "风险类型", "description": "风险类型", "sample": "示例风险类型"},
    "risk.followers": {"label": "关注人", "description": "风险关注人列表", "sample": "carol"},
    "risk.notice_users": {"label": "关注人", "description": "风险关注人列表", "sample": "carol"},
    "event.raw_event_id": {"label": "原始事件ID", "description": "事件原始ID", "sample": "raw-event-1"},
    "event.operator": {"label": "事件责任人", "description": "事件责任人列表", "sample": "alice"},
    "event.event_time": {
        "label": "事件发生时间",
        "description": "事件发生时间",
        "sample": "2026-12-22 10:00:00",
    },
    "event.event_source": {"label": "事件来源", "description": "事件来源", "sample": "api"},
    "event.strategy_id": {"label": "命中策略ID", "description": "事件命中策略ID", "sample": "1001"},
    "event.strategy_rule_id": {"label": "命中规则ID", "description": "事件命中规则ID", "sample": "2001"},
    "event.event_content": {"label": "事件描述", "description": "事件原始描述", "sample": "示例事件描述"},
    "event.event_type": {"label": "事件类型", "description": "事件类型", "sample": "login"},
    "event.event_data": {"label": "事件扩展数据", "description": "事件扩展字段数据", "sample": "{}"},
    "event.event_evidence": {"label": "事件证据", "description": "事件证据数据", "sample": "{}"},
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
        "event_end_time": "2026-12-22 10:05:00",
        "description": "示例风险描述",
        "hazard": "示例风险危害",
        "guidance": "示例处理指引",
        "url": "https://example.com/risk/1",
        "confirmers": "alice",
        "risk_label": "正常",
        "last_operate_time": "2026-12-22 11:00:00",
        "rule": "示例处理规则",
        "tags": "示例标签",
        "risk_type": "示例风险类型",
        "event_type": "示例风险类型",
        "followers": "carol",
        "notice_users": "carol",
    },
    "event": {
        "raw_event_id": "raw-event-1",
        "operator": "alice",
        "event_time": "2026-12-22 10:00:00",
        "event_source": "api",
        "strategy_id": "1001",
        "strategy_rule_id": "2001",
        "event_content": "示例事件描述",
        "event_type": "login",
        "event_data": {},
        "event_evidence": {},
    },
    "event_data": {},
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


def build_event_variable_token(field_name: str) -> str:
    """生成事件字段模板变量：合法标识符用 event.<字段>，否则用 event_data["字段"]。"""
    field_name = str(field_name or "").strip()
    if EVENT_FIELD_IDENTIFIER_RE.match(field_name):
        return f"event.{field_name}"
    return f"event_data[{json.dumps(field_name, ensure_ascii=False)}]"


def collect_strategy_event_variables(strategy) -> set:
    """收集策略事件数据/证据字段对应的模板变量。"""
    if not strategy:
        return set()
    extra_variables = set()
    for config_key in STRATEGY_EVENT_FIELD_CONFIG_KEYS:
        fields = strategy.get(config_key) if isinstance(strategy, dict) else getattr(strategy, config_key, None)
        for field in fields or []:
            if not isinstance(field, dict):
                continue
            field_name = field.get("field_name")
            if not isinstance(field_name, str) or not field_name.strip():
                continue
            if config_key == "event_evidence_field_configs" and not EVENT_FIELD_IDENTIFIER_RE.match(field_name.strip()):
                continue
            extra_variables.add(build_event_variable_token(field_name))
    return extra_variables


def get_allowed_variables(template_type: str, extra_variables: Optional[set] = None) -> set:
    allowed = set(TEMPLATE_TYPE_VARIABLES.get(template_type, set()))
    # 收敛模板只允许 convergence.* 变量，不接收策略或草稿事件字段
    if extra_variables and template_type != TemplateType.CONVERGENCE.value:
        allowed.update(extra_variables)
    return allowed


def get_variable_definitions(template_type: str, extra_variables: Optional[set] = None) -> list:
    return [
        {"token": token, **VARIABLE_DEFINITIONS.get(token, {"label": token, "description": "", "sample": ""})}
        for token in sorted(get_allowed_variables(template_type, extra_variables=extra_variables))
    ]


def _variable_group(token: str) -> str:
    if token.startswith("event.") or token.startswith("event_data["):
        return "event"
    from apps.notice.event_aggregation import parse_event_aggregate_token

    if parse_event_aggregate_token(token):
        return "event"
    return token.split(".", 1)[0]


def collect_event_aggregate_variable_definitions(
    field_tokens: Optional[set] = None,
    field_definitions: Optional[dict] = None,
    strategy=None,
) -> dict:
    """为可聚合的事件字段生成报告同款聚合变量定义。"""
    from apps.notice.event_aggregation import (
        AGGREGATE_SAMPLE_VALUES,
        SOURCE_EVENT_DATA,
        build_event_aggregate_token,
        parse_aggregatable_event_field_token,
        validate_event_aggregate_types,
    )
    from services.web.risk.constants import AggregationFunction

    definitions = {}
    field_definitions = field_definitions or {}
    for token in field_tokens or []:
        field_name = parse_aggregatable_event_field_token(token)
        if not field_name:
            continue
        field_definition = field_definitions.get(token) or VARIABLE_DEFINITIONS.get(
            token, {"label": field_name, "description": "", "sample": ""}
        )
        field_label = field_definition.get("label") or field_name
        source = SOURCE_EVENT_DATA if token.startswith("event_data[") else None
        for function in AggregationFunction:
            aggregate_token = build_event_aggregate_token(function.value, field_name, source=source)
            if validate_event_aggregate_types([aggregate_token], strategy=strategy):
                continue
            definitions[aggregate_token] = {
                "label": f"{function.label}:{field_label}",
                "description": f"对关联事件字段 {field_name} 做{function.label}",
                "sample": AGGREGATE_SAMPLE_VALUES.get(function.value, ""),
            }
    return definitions


def collect_event_field_variable_definitions(strategy=None, event_fields: Optional[list] = None) -> dict:
    """收集策略事件字段和草稿字段的变量定义。"""
    definitions = {}
    if strategy is not None:
        for config_key in STRATEGY_EVENT_FIELD_CONFIG_KEYS:
            fields = strategy.get(config_key) if isinstance(strategy, dict) else getattr(strategy, config_key, None)
            for field in fields or []:
                if not isinstance(field, dict):
                    continue
                field_name = field.get("field_name")
                if not isinstance(field_name, str) or not field_name.strip():
                    continue
                if config_key == "event_evidence_field_configs" and not EVENT_FIELD_IDENTIFIER_RE.match(
                    field_name.strip()
                ):
                    continue
                token = build_event_variable_token(field_name)
                definitions.setdefault(
                    token,
                    {
                        "label": str(field.get("display_name") or field_name),
                        "description": str(field.get("description") or ""),
                        "sample": "",
                    },
                )
    for field_name in event_fields or []:
        if not isinstance(field_name, str) or not field_name.strip():
            continue
        token = build_event_variable_token(field_name)
        definitions.setdefault(token, {"label": field_name.strip(), "description": "", "sample": ""})
    return definitions


def _format_sample_value(value) -> str:
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, default=str)
    return str(value)


def _resolve_token_sample(token: str, sample_context: Optional[dict]) -> Optional[str]:
    if not sample_context:
        return None
    if token.startswith("risk."):
        values = sample_context.get("risk") or {}
        key = token[len("risk.") :]
        return _format_sample_value(values.get(key)) if key in values else None
    if token.startswith("deadline."):
        values = sample_context.get("deadline") or {}
        key = token[len("deadline.") :]
        return _format_sample_value(values.get(key)) if key in values else None
    if token.startswith("event_data["):
        bucket = sample_context.get("event_data") or {}
        field_name = token[len("event_data[") : -1].strip().strip('"').strip("'")
        if field_name in bucket:
            return _format_sample_value(bucket.get(field_name))
        return None
    if token.startswith("event."):
        values = sample_context.get("event") or {}
        key = token[len("event.") :]
        if key in values:
            return _format_sample_value(values.get(key))
        if key in (sample_context.get("event_data") or {}):
            return _format_sample_value((sample_context.get("event_data") or {}).get(key))
        return None
    return None


def get_notification_template_variables(
    template_type: str,
    strategy=None,
    event_fields: Optional[list] = None,
    sample_context: Optional[dict] = None,
) -> list:
    """返回指定模板类型可用的模板变量定义，按变量分组排序。"""
    extra_definitions = collect_event_field_variable_definitions(strategy=strategy, event_fields=event_fields)
    allowed = get_allowed_variables(template_type, extra_variables=set(extra_definitions))
    aggregate_definitions = collect_event_aggregate_variable_definitions(
        field_tokens=allowed, field_definitions=extra_definitions, strategy=strategy
    )
    extra_definitions.update(aggregate_definitions)
    allowed.update(aggregate_definitions)
    group_order = {"risk": 0, "event": 1, "deadline": 2, "convergence": 3}
    result = []
    for token in sorted(allowed, key=lambda item: (group_order.get(_variable_group(item), 9), item)):
        definition = extra_definitions.get(token) or VARIABLE_DEFINITIONS.get(
            token, {"label": token, "description": "", "sample": ""}
        )
        real_sample = _resolve_token_sample(token, sample_context)
        result.append(
            {
                "group": _variable_group(token),
                "token": token,
                "label": definition.get("label", token),
                "description": definition.get("description", ""),
                "sample": real_sample if real_sample is not None else definition.get("sample", ""),
            }
        )
    return result
