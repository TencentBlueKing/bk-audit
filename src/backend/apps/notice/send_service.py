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

# 新链路通知服务：处理模板渲染、批次发送、事件入队、消息收敛与失败告警。

import json
import re
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, List, Optional

from blueapps.utils.logger import logger
from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.notice.channel_senders import ChannelSendResult, send_channel_batch
from apps.notice.constants import (
    NOTICE_CONVERGENCE_ITEM_LIMIT,
    NOTICE_CONVERGENCE_ITEM_LIST_MAX_LENGTH,
    NOTICE_CONVERGENCE_LOG_ID_LIMIT,
    NOTICE_CONVERGENCE_SENDING_TIMEOUT_MINUTES,
    NOTICE_DISPATCH_TIMEOUT_MINUTES,
    ConvergeBucketStatus,
    ConvergeStatus,
    EventType,
    NoticeChannel,
    RelateType,
    TemplateType,
)
from apps.notice.feature import is_wecom_group_enabled
from apps.notice.models import (
    NoticeConvergenceBucket,
    NoticeConvergenceRule,
    NoticeLogV2,
)
from apps.notice.template_engine import (
    TemplateRenderError,
    TemplateValidationError,
    build_deadline_context,
    get_sample_context,
    render_template,
    resolve_template,
)
from apps.notice.utils import build_dedup_key
from services.web.common.monitor import NoticeSendFailedEvent


@dataclass
class RetryableNoticeBatchError(Exception):
    """通知批次临时失败异常，用于触发任务重试。"""

    log_id: Any
    message: str

    def __str__(self) -> str:
        return self.message


class NoticeBucketEnqueueError(Exception):
    """收敛摘要输出投递入队失败，可回退桶状态等待下次补投。"""


def build_notice_context(log: NoticeLogV2) -> dict:
    """构建通知模板渲染上下文。"""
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
    """加载风险处理通知使用的策略模板规则。"""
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
    """渲染并发送单条新链路通知。"""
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
            risk_id=None if template_type == TemplateType.CONVERGENCE.value else str(log.relate_id or ""),
        )
        title, body = rendered["title"], rendered["body"]
    result = send_channel_batch(channel, log.receivers or [], title, body)
    return result, title, body


def _debug_json(debug_info: Any) -> str:
    """序列化发送调试信息。"""
    return json.dumps(debug_info, ensure_ascii=False, default=str)


def _try_claim_notice_log(log: NoticeLogV2, now=None) -> bool:
    """原子抢占通知行：claim_at 为空或已超时的行才可抢占，返回是否抢占成功。

    抢占成功后写 claim_at，避免正常任务与补偿任务同时处理同一行导致重复发送。
    """
    now = now or timezone.now()
    timeout_before = now - timedelta(minutes=NOTICE_DISPATCH_TIMEOUT_MINUTES)
    updated = (
        NoticeLogV2.objects.filter(
            id=log.id,
            schedule_at__isnull=True,
        )
        .filter(Q(claim_at__isnull=True) | Q(claim_at__lte=timeout_before))
        .update(claim_at=now)
    )
    return updated > 0


def _release_notice_log(log: NoticeLogV2) -> None:
    """清空抢占时间：发送完成（成功/最终失败）或重试前释放，允许补偿任务/下一次重试重新抢占。"""
    NoticeLogV2.objects.filter(id=log.id, claim_at__isnull=False).update(claim_at=None)


def mark_notice_success(log: NoticeLogV2, title: str, body: str, result: ChannelSendResult) -> None:
    """回写发送成功结果，并释放抢占。"""
    log.title = title
    log.content = body
    log.schedule_at = timezone.now()
    log.schedule_result = True
    log.debug_info = _debug_json(result.debug_info)
    log.claim_at = None
    log.save(update_fields=["title", "content", "schedule_at", "schedule_result", "debug_info", "claim_at"])


def mark_notice_failure(log: NoticeLogV2, title: str, body: str, result: ChannelSendResult) -> None:
    """回写最终发送失败结果，并释放抢占。"""
    log.title = title
    log.content = body
    log.schedule_at = timezone.now()
    log.schedule_result = False
    log.debug_info = _debug_json(result.debug_info)
    log.claim_at = None
    log.save(update_fields=["title", "content", "schedule_at", "schedule_result", "debug_info", "claim_at"])


def mark_notice_retry(log: NoticeLogV2, title: str, body: str, result: ChannelSendResult) -> None:
    """回写临时失败及待重试接收人，并释放抢占（允许下一次重试重新抢占）。"""
    if result.failed_receivers:
        log.receivers = result.failed_receivers
    log.title = title
    log.content = body
    log.debug_info = _debug_json(result.debug_info)
    log.claim_at = None
    log.save(update_fields=["receivers", "title", "content", "debug_info", "claim_at"])


def report_notice_send_failed_event(log: NoticeLogV2, result: ChannelSendResult) -> None:
    """正式通知最终失败时上报监控事件。"""
    """新链路正式通知最终失败时上报监控事件；测试发送和旧链路不上报。"""
    if getattr(log, "is_test", False):
        return
    msg_type = getattr(log, "msg_type", None) or []
    channel = str(msg_type[0]) if isinstance(msg_type, list) and msg_type else ""
    error_type = "unknown"
    for item in reversed(result.debug_info or []):
        if isinstance(item, dict) and item.get("error_type"):
            error_type = str(item["error_type"])
            break
    logger.error(
        "[NoticeSendFailed] log_id=%s event_type=%s channel=%s error_type=%s error=%s",
        getattr(log, "id", None),
        getattr(log, "event_type", ""),
        channel,
        error_type,
        (result.error or "")[:500],
    )
    try:
        NoticeSendFailedEvent(
            target=str(getattr(log, "relate_id", "") or f"notice_log_{getattr(log, 'id', '')}"),
            context={
                "event_type": str(getattr(log, "event_type", "") or ""),
                "channel": channel,
                "error_type": error_type,
            },
            extra={
                "log_id": getattr(log, "id", ""),
                "error": (result.error or "")[:300],
            },
        ).async_report()
    except Exception:  # NOCC:broad-except(上报失败不能影响发送任务结果)
        logger.exception("[NoticeSendFailed] report monitor event failed log_id=%s", getattr(log, "id", None))


def _find_final_partial_failure(raw_debug: Any) -> Optional[dict]:
    """从既有调试信息中找回此前已确认的最终失败部分，避免重试成功后丢失。"""
    if not raw_debug:
        return None
    try:
        debug_info = json.loads(raw_debug)
    except (TypeError, ValueError, json.JSONDecodeError):
        return None
    if not isinstance(debug_info, list):
        return None
    for item in reversed(debug_info):
        if isinstance(item, dict) and item.get("error_type") == "FinalPartialFailure":
            return item
    return None


def _ensure_final_partial_debug(debug_info: Any, marker: Optional[dict]) -> list:
    items = list(debug_info or [])
    if marker is None:
        return items
    if any(isinstance(item, dict) and item.get("error_type") == "FinalPartialFailure" for item in items):
        return items
    return [marker, *items]


def _delete_bucket(bucket_id: Any) -> None:
    """删除已完成的收敛桶。"""
    if bucket_id:
        NoticeConvergenceBucket.objects.filter(id=bucket_id).delete()


def _mark_bucket_failed(bucket_id: Any) -> None:
    """标记收敛桶为失败。"""
    if not bucket_id:
        return
    NoticeConvergenceBucket.objects.filter(id=bucket_id).update(
        status=ConvergeBucketStatus.FAILED.value,
        active_key=None,
        updated_at=timezone.now(),
    )


def _reset_bucket_for_retry(bucket_id: Any) -> None:
    """投递入队失败时回退为活跃桶，等待下轮结算复用原输出行重新入队。"""
    if not bucket_id:
        return
    NoticeConvergenceBucket.objects.filter(id=bucket_id).update(
        status=ConvergeBucketStatus.ACTIVE.value,
        active_key=None,
        updated_at=timezone.now(),
    )


def process_notice_batch(
    log_ids: Any,
    context: Optional[dict] = None,
    retry_attempt: int = 0,
    max_retries: int = 3,
    bucket_id: Any = None,
) -> list:
    """处理通知批次发送、重试和结果回写。"""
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
        # 原子抢占：claim_at 为空或超时的行才可处理；被正常任务/补偿任务占用则跳过，避免重复发送。
        if not _try_claim_notice_log(log):
            continue
        # 抢占成功后重新读取该行最新状态：批量加载与本行抢占之间，其他任务可能已完成部分
        # 接收人并经 mark_notice_retry 收窄 receivers（如 [A,B]→[B]）后释放抢占，
        # 沿用先前加载的旧对象会把已成功的接收人再次发出。
        fresh = NoticeLogV2.objects.filter(id=log.id, schedule_at__isnull=True).first()
        if fresh is None:
            continue
        log = fresh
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
        preserved_final_failure = _find_final_partial_failure(log.debug_info)
        if preserved_final_failure:
            result.debug_info = _ensure_final_partial_debug(result.debug_info, preserved_final_failure)
            if result.success:
                # 重试只覆盖了可重试部分；此前永久失败的部分仍需保留为最终失败
                result = ChannelSendResult(
                    success=False,
                    retryable=False,
                    failed_receivers=list(preserved_final_failure.get("failed_receivers") or []),
                    debug_info=result.debug_info,
                    error=str(preserved_final_failure.get("error") or "部分接收人最终发送失败"),
                )
        if result.success:
            mark_notice_success(log, title, body, result)
            results.append({"log_id": log.id, "success": True})
            continue
        if result.retryable and retry_attempt < max_retries:
            mark_notice_retry(log, title, body, result)
            raise RetryableNoticeBatchError(log_id=log.id, message=result.error or "通知发送失败")
        mark_notice_failure(log, title, body, result)
        report_notice_send_failed_event(log, result)
        if bucket_id:
            _mark_bucket_failed(bucket_id)
        results.append({"log_id": log.id, "success": False, "error": result.error})
    if bucket_id and results and all(item.get("success") for item in results):
        _delete_bucket(bucket_id)
    return results


def _receiver_final_value(receiver: Any) -> str:
    """提取接收对象的收敛标识。"""
    """提取接收对象用于收敛桶的唯一标识；企业微信群取 chat_id。"""
    if isinstance(receiver, dict):
        if receiver.get("chat_id") is not None:
            return str(receiver.get("chat_id") or "").strip()
        if receiver.get("value") is not None:
            return str(receiver.get("value") or "").strip()
        if receiver.get("username") is not None:
            return str(receiver.get("username") or "").strip()
        if receiver.get("email") is not None:
            return str(receiver.get("email") or "").strip()
        return ""
    if receiver is None:
        return ""
    return str(receiver).strip()


def _unique_final_recipients(receivers: List[Any]) -> List[str]:
    """校验并去重最终接收人标识。"""
    result = []
    seen = set()
    for receiver in receivers:
        value = _receiver_final_value(receiver)
        if not value:
            raise ValidationError({"receivers": "接收对象缺少有效标识"})
        if len(value) > 128:
            raise ValidationError({"receivers": "接收对象标识长度不能超过 128"})
        if value in seen:
            continue
        seen.add(value)
        result.append(value)
    if not result:
        raise ValidationError({"receivers": "receivers 不能为空"})
    return result


def _validate_emit_batches(batches: Any) -> List[dict]:
    """校验并规范化事件通知批次。"""
    if not isinstance(batches, list) or not batches:
        raise ValidationError({"batches": "batches 不能为空"})
    normalized = []
    for item in batches:
        if not isinstance(item, dict):
            raise ValidationError({"batches": "batches 每项必须为对象"})
        channel = item.get("channel")
        if channel not in NoticeChannel.values:
            raise ValidationError({"channel": f"不支持的渠道: {channel}"})
        if channel == NoticeChannel.WECOM_GROUP.value and not is_wecom_group_enabled():
            raise ValidationError({"channel": "企业微信群通知未启用"})
        batch_key = item.get("batch_key")
        if batch_key is None or not str(batch_key).strip():
            raise ValidationError({"batch_key": "batch_key 不能为空"})
        receivers = item.get("receivers")
        if not isinstance(receivers, list) or not receivers:
            raise ValidationError({"receivers": "receivers 不能为空"})
        if channel != NoticeChannel.MAIL.value:
            for receiver in receivers:
                value = _receiver_final_value(receiver)
                if "@" in value:
                    raise ValidationError({"receivers": "邮箱成员仅支持邮件渠道"})
        recipients = _unique_final_recipients(receivers)
        original_receivers = item.get("original_receivers")
        if original_receivers is None:
            original_receivers = list(receivers)
        if not isinstance(original_receivers, list):
            raise ValidationError({"original_receivers": "original_receivers 必须为列表"})
        normalized.append(
            {
                "channel": channel,
                "batch_key": str(batch_key).strip(),
                "receivers": list(receivers),
                "original_receivers": list(original_receivers),
                "recipients": recipients,
            }
        )
    return normalized


def _find_enabled_convergence_rule(event_type: str) -> Optional[NoticeConvergenceRule]:
    """查找事件类型启用的收敛规则。"""
    for rule in NoticeConvergenceRule.objects.filter(enabled=True).order_by("id"):
        if event_type in (rule.event_types or []):
            return rule
    return None


def _active_bucket_key(event_type: str, final_recipient: str, channel: str, scene_id: int) -> str:
    """生成收敛活跃桶唯一键。"""
    return f"{event_type}:{final_recipient}:{channel}:{scene_id}"


def _append_log_to_convergence_bucket(
    *,
    rule: NoticeConvergenceRule,
    event_type: str,
    final_recipient: str,
    channel: str,
    scene_id: int,
    log_id: int,
    now,
) -> NoticeConvergenceBucket:
    """将源通知行追加到对应接收人的收敛桶。"""
    active_key = _active_bucket_key(event_type, final_recipient, channel, scene_id)
    snapshot = {
        "rule_id": rule.id,
        "name": rule.name,
        "window_minutes": rule.window_minutes,
        "snapshot_at": now.isoformat(),
    }
    window_minutes = int(rule.window_minutes or 0) or 5
    bucket = None
    for _ in range(3):
        bucket = (
            NoticeConvergenceBucket.objects.select_for_update()
            .filter(active_key=active_key, status=ConvergeBucketStatus.ACTIVE.value)
            .first()
        )
        if bucket is not None:
            # 窗口已到期但定时结算尚未执行时，释放活跃键并保留旧桶等待结算，不能继续追加新消息
            if now < bucket.window_end:
                break
            bucket.active_key = None
            bucket.save(update_fields=["active_key", "updated_at"])
            bucket = None
        try:
            with transaction.atomic():
                bucket = NoticeConvergenceBucket.objects.create(
                    event_type=event_type,
                    final_recipient=final_recipient,
                    channel=channel,
                    scene_id=scene_id,
                    rule_snapshot=snapshot,
                    notice_log_ids=[],
                    window_start=now,
                    window_end=now + timedelta(minutes=window_minutes),
                    status=ConvergeBucketStatus.ACTIVE.value,
                    active_key=active_key,
                    count=0,
                )
            break
        except IntegrityError:
            continue
    else:
        raise ValidationError({"bucket": "收敛窗口并发创建失败，请重试"})
    if bucket is None:
        raise ValidationError({"bucket": "收敛窗口并发创建失败，请重试"})

    log_ids = list(bucket.notice_log_ids or [])
    if log_id in log_ids:
        return bucket
    if len(log_ids) < NOTICE_CONVERGENCE_LOG_ID_LIMIT:
        log_ids.append(log_id)
        bucket.notice_log_ids = log_ids
    bucket.count = int(bucket.count or 0) + 1
    bucket.save(update_fields=["notice_log_ids", "count", "updated_at"])
    return bucket


def _enqueue_notice_batch(log_ids: List[int], context: Optional[dict] = None, bucket_id: Any = None) -> None:
    """投递通知批次发送任务。

    事件入队可能发生在调用方事务内，需等事务提交后再投递，避免 worker 查不到尚未提交的行。
    """
    from apps.notice.tasks import send_notice_batch

    if not log_ids:
        return
    log_ids = list(log_ids)
    transaction.on_commit(lambda: send_notice_batch.delay(log_ids=log_ids, context=context, bucket_id=bucket_id))


def recover_stuck_notice_batches(now=None) -> int:
    """补偿投递失败/丢失的普通通知行。

    未命中收敛的普通通知通过 transaction.on_commit 投递 send_notice_batch；若 delay()
    发布失败（队列不可用/连接异常），通知行已提交但任务未入队，且旧扫描器排除新事件行，
    相同事件重放命中 dedup_key 也会跳过入队，导致该通知永远不发。

    这里扫描「新链路普通行（event_type 非空、converge_status=normal、is_test=false）、
    schedule_at 为空、创建超过超时阈值、且未被抢占或抢占已超时」的行，重新投递
    send_notice_batch（不重走 emit_notice_event，避免重复推进催单计数/升级时间）。
    实际发送由 process_notice_batch 内的原子抢占兜底，避免与正常任务重复发送。
    返回补投的行数。
    """
    from apps.notice.tasks import send_notice_batch

    now = now or timezone.now()
    cutoff = now - timedelta(minutes=NOTICE_DISPATCH_TIMEOUT_MINUTES)
    stuck_ids = list(
        NoticeLogV2.objects.filter(
            event_type__isnull=False,
            converge_status=ConvergeStatus.NORMAL.value,
            is_test=False,
            schedule_at__isnull=True,
            create_at__lte=cutoff,
        )
        .filter(Q(claim_at__isnull=True) | Q(claim_at__lte=cutoff))
        .order_by("id")
        .values_list("id", flat=True)
    )
    if not stuck_ids:
        return 0
    send_notice_batch.delay(log_ids=stuck_ids)
    logger.info("[NoticeDispatchRecover] re-enqueued %s stuck normal logs ids=%s", len(stuck_ids), stuck_ids)
    return len(stuck_ids)


def _build_emit_dedup_key(
    *,
    event_type: str,
    risk_id: Any,
    cycle_no: int,
    channel: str,
    batch_key: str,
    source_id: Any = None,
    reminder_seq: Any = None,
) -> str:
    """按事件类型生成通知幂等键。"""
    """按事件类型生成幂等键：关闭/误报不带 source_id，催单/升级按方案专用键。"""
    if event_type == EventType.OVERDUE.value:
        return build_dedup_key("notice_event", event_type, risk_id, cycle_no, reminder_seq, channel)
    if event_type == EventType.ESCALATE.value:
        return build_dedup_key("notice_event", event_type, risk_id, cycle_no, channel)
    if event_type == EventType.CLOSE_MISREPORT.value:
        return build_dedup_key("notice_event", event_type, risk_id, cycle_no, channel, batch_key)
    parts = ["notice_event", event_type, risk_id, cycle_no, channel, batch_key]
    # 可重复事件（转单风险处理、套餐执行失败）带 source_id；确认通知不带。
    if event_type in (EventType.RISK_PROCESS.value, EventType.PACKAGE_FAILED.value):
        parts.append(source_id or "")
    return build_dedup_key(*parts)


def emit_notice_event(
    *,
    event_type: str,
    risk_id: str,
    scene_id: int = 0,
    cycle_no: int = 1,
    batches: List[dict],
    source_id: Any = None,
    rule=None,
    reminder_seq: Any = None,
) -> dict:
    """通知事件统一入队入口。"""
    """A 侧统一事件入队入口：校验、幂等写行、收敛入桶并投递发送任务。"""
    if event_type not in EventType.values:
        raise ValidationError({"event_type": f"不支持的事件类型: {event_type}"})
    if risk_id is None or not str(risk_id).strip():
        raise ValidationError({"risk_id": "risk_id 不能为空"})
    try:
        scene_id = int(scene_id or 0)
    except (TypeError, ValueError) as error:
        raise ValidationError({"scene_id": "scene_id 必须为整数"}) from error
    try:
        cycle_no = int(cycle_no if cycle_no is not None else 1)
    except (TypeError, ValueError) as error:
        raise ValidationError({"cycle_no": "cycle_no 必须为整数"}) from error
    if event_type == EventType.OVERDUE.value:
        if reminder_seq is None:
            reminder_seq = source_id
        if reminder_seq is None:
            raise ValidationError({"reminder_seq": "催单事件必须提供 reminder_seq"})

    normalized_batches = _validate_emit_batches(batches)
    convergence_rule = _find_enabled_convergence_rule(event_type)
    now = timezone.now()
    log_ids: List[int] = []
    new_normal_log_ids: List[int] = []
    held_flags: List[bool] = []

    with transaction.atomic():
        for batch in normalized_batches:
            dedup_key = _build_emit_dedup_key(
                event_type=event_type,
                risk_id=risk_id,
                cycle_no=cycle_no,
                channel=batch["channel"],
                batch_key=batch["batch_key"],
                source_id=source_id,
                reminder_seq=reminder_seq,
            )
            existing = NoticeLogV2.objects.filter(dedup_key=dedup_key).first()
            if existing:
                log_ids.append(existing.id)
                held_flags.append(existing.converge_status == ConvergeStatus.HELD.value)
                continue
            converge_status = ConvergeStatus.HELD.value if convergence_rule else ConvergeStatus.NORMAL.value
            try:
                with transaction.atomic():
                    log = NoticeLogV2.objects.create(
                        relate_type=RelateType.RISK.value,
                        relate_id=str(risk_id),
                        agg_key=None,
                        msg_type=[batch["channel"]],
                        receivers=batch["receivers"],
                        original_receivers=batch["original_receivers"],
                        event_type=event_type,
                        converge_status=converge_status,
                        is_test=False,
                        dedup_key=dedup_key,
                    )
            except IntegrityError:
                existing = NoticeLogV2.objects.filter(dedup_key=dedup_key).first()
                if existing:
                    log_ids.append(existing.id)
                    held_flags.append(existing.converge_status == ConvergeStatus.HELD.value)
                    continue
                raise
            log_ids.append(log.id)
            held_flags.append(convergence_rule is not None)
            if convergence_rule:
                for final_recipient in batch["recipients"]:
                    _append_log_to_convergence_bucket(
                        rule=convergence_rule,
                        event_type=event_type,
                        final_recipient=final_recipient,
                        channel=batch["channel"],
                        scene_id=scene_id,
                        log_id=log.id,
                        now=now,
                    )
            else:
                new_normal_log_ids.append(log.id)

    unique_log_ids = list(dict.fromkeys(log_ids))
    if new_normal_log_ids:
        _enqueue_notice_batch(new_normal_log_ids)
    return {
        "log_ids": unique_log_ids,
        "held": bool(held_flags) and all(held_flags),
    }


def _bucket_output_dedup_key(bucket: NoticeConvergenceBucket) -> str:
    """生成收敛出窗行幂等键。"""
    return build_dedup_key(
        "convergence_out",
        bucket.event_type,
        bucket.final_recipient,
        bucket.channel,
        bucket.scene_id,
        bucket.id,
    )


def _find_bucket_output_log(bucket: NoticeConvergenceBucket) -> Optional[NoticeLogV2]:
    """查询收敛桶的出窗发送行。"""
    return NoticeLogV2.objects.filter(dedup_key=_bucket_output_dedup_key(bucket)).first()


def _bucket_source_logs(bucket: NoticeConvergenceBucket) -> List[NoticeLogV2]:
    """按桶记录顺序加载源通知行。"""
    log_ids = list(bucket.notice_log_ids or [])
    if not log_ids:
        return []
    logs = {log.id: log for log in NoticeLogV2.objects.filter(id__in=log_ids)}
    return [logs[log_id] for log_id in log_ids if log_id in logs]


def _resolve_bucket_receiver(bucket: NoticeConvergenceBucket, source_logs: List[NoticeLogV2]) -> Any:
    """还原收敛桶对应的发送接收对象。"""
    if bucket.channel != NoticeChannel.WECOM_GROUP.value:
        return bucket.final_recipient
    for source in source_logs:
        for receiver in source.receivers or []:
            if _receiver_final_value(receiver) == bucket.final_recipient:
                return receiver
    return bucket.final_recipient


def _format_local_datetime(value) -> str:
    """格式化本地时间字符串。"""
    if not value:
        return ""
    if timezone.is_naive(value):
        value = timezone.make_aware(value)
    return timezone.localtime(value).strftime("%Y-%m-%d %H:%M:%S")


def _event_type_label(value: str) -> str:
    """获取事件类型展示名称。"""
    try:
        return str(EventType(value).label)
    except Exception:
        return str(value or "")


def _scene_name(scene_id: int) -> str:
    """查询场景展示名称。"""
    if not scene_id:
        return ""
    try:
        from services.web.scene.models import Scene

        return Scene.objects.filter(scene_id=scene_id).values_list("name", flat=True).first() or ""
    except Exception:  # NOCC:broad-except(场景名称仅用于摘要展示，查询失败不阻断发送)
        logger.warning("[NoticeConvergence] query scene name failed scene_id=%s", scene_id)
        return ""


def _compact_summary_line(text: Any) -> str:
    """提取正文首行作为摘要。"""
    """从正文提取首行有效摘要，去掉少量 Markdown/HTML 标记。"""
    for raw_line in str(text or "").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        line = re.sub(r"<[^>]+>", "", line)
        line = line.replace("**", "").replace("__", "")
        line = re.sub(r"^[#>*\-\s]+", "", line).strip()
        if line:
            return line[:200]
    return ""


def _stored_notice_summary(log: NoticeLogV2) -> str:
    """优先使用已落库的通知标题或正文摘要，避免收敛阶段重复渲染。"""
    stored_title = str(getattr(log, "title", "") or "").strip()
    if stored_title:
        return stored_title
    return _compact_summary_line(getattr(log, "content", "") or "")


def _summary_source_title(log: NoticeLogV2) -> str:
    """渲染源通知标题，空标题时回退正文或风险标题。"""
    """按最新模板渲染单条源通知标题；企业微信无标题时回退正文首行/风险标题。"""
    stored_summary = _stored_notice_summary(log)
    if stored_summary:
        return stored_summary
    try:
        msg_type = log.msg_type or []
        if not isinstance(msg_type, list) or len(msg_type) != 1:
            raise ValueError("源通知渠道非法")
        channel = msg_type[0]
        context = build_notice_context(log)
        strategy_rule = load_strategy_rule(log)
        resolved = resolve_template(
            rule=strategy_rule,
            event_type=log.event_type,
            channel=channel,
            converge_status=ConvergeStatus.NORMAL.value,
        )
        rendered = render_template(
            log.event_type,
            channel,
            resolved.get("title", ""),
            resolved.get("body", ""),
            context,
            risk_id=str(log.relate_id or ""),
        )
        title = str(rendered.get("title") or "").strip()
        if title:
            return title
        # rtx/wecom_group 内置模板 title 为空，不能丢弃条目；优先取渲染正文首行。
        body_summary = _compact_summary_line(rendered.get("body"))
        if body_summary:
            return body_summary
        risk_title = str((context.get("risk") or {}).get("title") or "").strip()
        if risk_title:
            return risk_title
        return ""
    except Exception as error:  # NOCC:broad-except(单条源通知摘要渲染失败不能阻断整个收敛摘要)
        logger.warning(
            "[NoticeConvergence] render source title failed log_id=%s error=%s",
            getattr(log, "id", None),
            error,
        )
        return str(getattr(log, "title", "") or getattr(log, "relate_id", "") or "").strip()


def _build_convergence_item_list(bucket: NoticeConvergenceBucket, source_logs: List[NoticeLogV2]) -> str:
    """生成收敛摘要消息列表并处理截断。"""
    titles = []
    for source in source_logs:
        if len(titles) >= NOTICE_CONVERGENCE_ITEM_LIMIT:
            break
        title = _summary_source_title(source)
        if title:
            titles.append(title)
    joined = "；".join(titles)
    total = int(bucket.count or len(source_logs))
    truncated = total > len(titles) or len(source_logs) > len(titles)
    if not truncated and len(joined) > NOTICE_CONVERGENCE_ITEM_LIST_MAX_LENGTH:
        truncated = True
    suffix = f"等共{total}条" if truncated else ""
    if suffix:
        available = max(0, NOTICE_CONVERGENCE_ITEM_LIST_MAX_LENGTH - len(suffix) - 1)
        if len(joined) > available:
            joined = joined[:available]
        return f"{joined}；{suffix}" if joined else suffix
    return joined


def _convergence_url() -> str:
    """生成摘要查看全部消息链接。"""
    try:
        from apps.meta.utils.saas import get_saas_url

        return get_saas_url(settings.APP_CODE) or ""
    except Exception:  # NOCC:broad-except(摘要链接仅用于展示，获取失败不阻断发送)
        logger.warning("[NoticeConvergence] build saas url failed")
        return ""


def build_convergence_context(
    bucket: NoticeConvergenceBucket,
    source_logs: List[NoticeLogV2],
) -> dict:
    """构建收敛摘要模板上下文。"""
    snapshot = bucket.rule_snapshot or {}
    window_minutes = snapshot.get("window_minutes")
    window = f"{window_minutes}分钟" if window_minutes is not None else ""
    return {
        "convergence": {
            "window": window,
            "count": str(bucket.count if bucket.count is not None else len(source_logs)),
            "event_type": _event_type_label(bucket.event_type),
            "scene": _scene_name(bucket.scene_id),
            "rule_name": str(snapshot.get("name") or ""),
            "start_time": _format_local_datetime(bucket.window_start),
            "end_time": _format_local_datetime(bucket.window_end),
            "item_list": _build_convergence_item_list(bucket, source_logs),
            "url": _convergence_url(),
        }
    }


def _create_bucket_output_log(bucket: NoticeConvergenceBucket, source_logs: List[NoticeLogV2]) -> NoticeLogV2:
    """创建或复用收敛桶出窗发送行。"""
    dedup_key = _bucket_output_dedup_key(bucket)
    existing = NoticeLogV2.objects.filter(dedup_key=dedup_key).first()
    if existing:
        return existing
    receiver = _resolve_bucket_receiver(bucket, source_logs)
    source = source_logs[0]
    is_summary = int(bucket.count or 0) >= 2
    defaults = {
        "relate_type": source.relate_type or RelateType.RISK.value,
        "relate_id": source.relate_id,
        "agg_key": None if is_summary else source.agg_key,
        "msg_type": [bucket.channel],
        "receivers": [receiver],
        "original_receivers": [receiver],
        "event_type": bucket.event_type,
        "converge_status": ConvergeStatus.SUMMARY.value if is_summary else ConvergeStatus.NORMAL.value,
        "is_test": False,
        "dedup_key": dedup_key,
    }
    try:
        with transaction.atomic():
            return NoticeLogV2.objects.create(**defaults)
    except IntegrityError:
        existing = NoticeLogV2.objects.filter(dedup_key=dedup_key).first()
        if existing:
            return existing
        raise


def _dispatch_bucket_output(bucket: NoticeConvergenceBucket, source_logs: List[NoticeLogV2]) -> Optional[int]:
    """为收敛桶出窗行准备上下文并投递发送。"""
    if not source_logs:
        _mark_bucket_failed(bucket.id)
        return None
    is_summary = int(bucket.count or 0) >= 2
    summary_context = build_convergence_context(bucket, source_logs) if is_summary else None
    output = _find_bucket_output_log(bucket) or _create_bucket_output_log(bucket, source_logs)
    if output.schedule_result is True:
        _delete_bucket(bucket.id)
        return output.id
    if output.schedule_at is not None and output.schedule_result is False:
        _mark_bucket_failed(bucket.id)
        return output.id
    NoticeConvergenceBucket.objects.filter(id=bucket.id).update(updated_at=timezone.now())
    try:
        _enqueue_notice_batch([output.id], context=summary_context, bucket_id=bucket.id)
    except Exception as error:  # NOCC:broad-except(入队失败需保留桶可恢复，不能标终态失败)
        raise NoticeBucketEnqueueError(str(error)) from error
    return output.id


def settle_convergence_bucket(bucket_id: Any) -> Optional[int]:
    """抢占并结算单个到期收敛桶。"""
    """抢占并结算单个到期收敛桶。"""
    now = timezone.now()
    claimed = NoticeConvergenceBucket.objects.filter(id=bucket_id, status=ConvergeBucketStatus.ACTIVE.value,).update(
        status=ConvergeBucketStatus.SENDING.value,
        active_key=None,
        updated_at=now,
    )
    if not claimed:
        return None
    bucket = NoticeConvergenceBucket.objects.filter(id=bucket_id).first()
    if not bucket:
        return None
    try:
        source_logs = _bucket_source_logs(bucket)
        return _dispatch_bucket_output(bucket, source_logs)
    except NoticeBucketEnqueueError:
        logger.exception("[NoticeConvergence] enqueue bucket output failed bucket_id=%s", bucket_id)
        _reset_bucket_for_retry(bucket_id)
        return None
    except Exception:  # NOCC:broad-except(结算失败需标记桶 failed 保留补偿)
        logger.exception("[NoticeConvergence] settle bucket failed bucket_id=%s", bucket_id)
        _mark_bucket_failed(bucket_id)
        return None


def recover_convergence_bucket(bucket: NoticeConvergenceBucket) -> Optional[int]:
    """恢复发送超时的收敛桶。"""
    """恢复 sending 超时桶：复用已有出窗行，不重复插入。"""
    try:
        output = _find_bucket_output_log(bucket)
        if output:
            if output.schedule_result is True:
                _delete_bucket(bucket.id)
                return output.id
            if output.schedule_at is not None and output.schedule_result is False:
                _mark_bucket_failed(bucket.id)
                return output.id
        source_logs = _bucket_source_logs(bucket)
        if not source_logs:
            _mark_bucket_failed(bucket.id)
            return None
        return _dispatch_bucket_output(bucket, source_logs)
    except NoticeBucketEnqueueError:
        logger.exception("[NoticeConvergence] enqueue bucket output failed bucket_id=%s", bucket.id)
        _reset_bucket_for_retry(bucket.id)
        return None
    except Exception:  # NOCC:broad-except(恢复失败需标记桶 failed 保留补偿)
        logger.exception("[NoticeConvergence] recover bucket failed bucket_id=%s", bucket.id)
        _mark_bucket_failed(bucket.id)
        return None


def settle_due_convergence_buckets() -> dict:
    """周期任务：结算到期桶并恢复超时桶。"""
    """周期任务：结算到期桶，并恢复 sending 超时桶。"""
    now = timezone.now()
    due_ids = list(
        NoticeConvergenceBucket.objects.filter(
            status=ConvergeBucketStatus.ACTIVE.value,
            window_end__lte=now,
        )
        .order_by("window_end", "id")
        .values_list("id", flat=True)[:100]
    )
    settled = 0
    for bucket_id in due_ids:
        if settle_convergence_bucket(bucket_id) is not None:
            settled += 1

    timeout_at = now - timedelta(minutes=NOTICE_CONVERGENCE_SENDING_TIMEOUT_MINUTES)
    stuck_buckets = list(
        NoticeConvergenceBucket.objects.filter(
            status=ConvergeBucketStatus.SENDING.value,
            updated_at__lte=timeout_at,
        ).order_by("updated_at", "id")[:100]
    )
    recovered = 0
    for bucket in stuck_buckets:
        if recover_convergence_bucket(bucket) is not None:
            recovered += 1
    return {"settled": settled, "recovered": recovered}
