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
from dataclasses import dataclass
from typing import Any, Optional

from django.utils import timezone

from apps.notice.channel_senders import ChannelSendResult, send_channel_batch
from apps.notice.constants import ConvergeStatus, EventType, TemplateType
from apps.notice.models import NoticeLogV2
from apps.notice.template_engine import (
    TemplateRenderError,
    TemplateValidationError,
    build_deadline_context,
    get_sample_context,
    render_template,
    resolve_template,
)


@dataclass
class RetryableNoticeBatchError(Exception):
    log_id: Any
    message: str

    def __str__(self) -> str:
        return self.message


def build_notice_context(log: NoticeLogV2) -> dict:
    if log.converge_status == ConvergeStatus.SUMMARY.value:
        raise TemplateRenderError("收敛摘要通知缺少渲染上下文")
    risk_id = log.relate_id
    if not risk_id:
        raise TemplateRenderError("通知缺少关联风险ID，无法构建渲染上下文")
    try:
        context = get_sample_context(sample_type="risk", risk_id=risk_id)
    except TemplateValidationError as error:
        raise TemplateRenderError(str(error)) from error
    if log.event_type in (EventType.OVERDUE.value, EventType.ESCALATE.value):
        context["deadline"] = build_deadline_context(str(risk_id))
    return context


def load_strategy_rule(log: NoticeLogV2):
    if log.event_type != EventType.RISK_PROCESS.value or not log.relate_id:
        return None
    try:
        from services.web.risk.models import Risk

        risk = Risk.objects.filter(risk_id=log.relate_id).first()
        if not risk:
            return None
        # 全局策略建单时 strategy_rule_id 与 dispatch_rule_id 通常同时存在，
        # 其通知模板配置在 DispatchRule 上，因此优先使用分派规则。
        if getattr(risk, "dispatch_rule_id", None):
            dispatch_rule = getattr(risk, "dispatch_rule", None)
            if dispatch_rule:
                return dispatch_rule
        if getattr(risk, "strategy_rule_id", None):
            return getattr(risk, "strategy_rule", None)
        return None
    except Exception:
        return None


def send_notice_log(
    log: NoticeLogV2,
    context: Optional[dict] = None,
    rule=None,
) -> tuple:
    msg_type = log.msg_type or []
    if not isinstance(msg_type, list) or len(msg_type) != 1:
        raise TemplateRenderError("新链路通知必须且只能包含一个渠道")
    channel = msg_type[0]
    if log.is_test and log.content is not None:
        title, body = log.title or "", log.content or ""
    else:
        render_context = context or build_notice_context(log)
        strategy_rule = rule if rule is not None else load_strategy_rule(log)
        resolved = resolve_template(
            rule=strategy_rule,
            event_type=log.event_type,
            channel=channel,
            converge_status=log.converge_status or ConvergeStatus.NORMAL.value,
        )
        template_type = (
            TemplateType.CONVERGENCE.value if log.converge_status == ConvergeStatus.SUMMARY.value else log.event_type
        )
        rendered = render_template(
            template_type,
            channel,
            resolved.get("title", ""),
            resolved.get("body", ""),
            render_context,
        )
        title, body = rendered["title"], rendered["body"]
    result = send_channel_batch(channel, log.receivers or [], title, body)
    return result, title, body


def _debug_json(debug_info: Any) -> str:
    return json.dumps(debug_info, ensure_ascii=False, default=str)


def mark_notice_success(log: NoticeLogV2, title: str, body: str, result: ChannelSendResult) -> None:
    log.title = title
    log.content = body
    log.schedule_at = timezone.now()
    log.schedule_result = True
    log.debug_info = _debug_json(result.debug_info)
    log.save(update_fields=["title", "content", "schedule_at", "schedule_result", "debug_info"])


def mark_notice_failure(log: NoticeLogV2, title: str, body: str, result: ChannelSendResult) -> None:
    log.title = title
    log.content = body
    log.schedule_at = timezone.now()
    log.schedule_result = False
    log.debug_info = _debug_json(result.debug_info)
    log.save(update_fields=["title", "content", "schedule_at", "schedule_result", "debug_info"])


def mark_notice_retry(log: NoticeLogV2, title: str, body: str, result: ChannelSendResult) -> None:
    if result.failed_receivers:
        log.receivers = result.failed_receivers
    log.title = title
    log.content = body
    log.debug_info = _debug_json(result.debug_info)
    log.save(update_fields=["receivers", "title", "content", "debug_info"])


def process_notice_batch(
    log_ids: Any,
    context: Optional[dict] = None,
    retry_attempt: int = 0,
    max_retries: int = 3,
) -> list:
    if isinstance(log_ids, (int, str)):
        log_ids = [log_ids]
    logs = list(
        NoticeLogV2.objects.filter(
            id__in=log_ids or [],
            event_type__isnull=False,
            schedule_at__isnull=True,
        )
        .exclude(converge_status=ConvergeStatus.HELD.value)
        .order_by("id")
    )
    results = []
    for log in logs:
        try:
            result, title, body = send_notice_log(log, context=context)
        except Exception as error:  # NOCC:broad-except(单条发送异常需落失败结果，不吞消息)
            result = ChannelSendResult(
                success=False,
                retryable=False,
                debug_info=[{"error": str(error), "error_type": type(error).__name__}],
                error=str(error),
            )
            title, body = log.title or "", log.content or ""
        if result.success:
            mark_notice_success(log, title, body, result)
            results.append({"log_id": log.id, "success": True})
            continue
        if result.retryable and retry_attempt < max_retries:
            mark_notice_retry(log, title, body, result)
            raise RetryableNoticeBatchError(log_id=log.id, message=result.error or "通知发送失败")
        mark_notice_failure(log, title, body, result)
        results.append({"log_id": log.id, "success": False, "error": result.error})
    return results
