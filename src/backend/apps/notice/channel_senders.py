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

# 新链路通知渠道发送适配：将已渲染内容发送到各渠道并统一返回发送结果。

import hashlib
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List

from bk_resource import api
from blueapps.utils.logger import logger
from django.conf import settings
from django.core.cache import cache
from django.db import transaction

from apps.notice.constants import MsgType
from apps.notice.feature import is_external_email_enabled, is_wecom_group_enabled
from apps.notice.models import NoticeGroup
from core.lock import CacheLock


@dataclass
class ChannelSendResult:
    """渠道发送统一结果。"""

    success: bool = True
    retryable: bool = False
    failed_receivers: List[Any] = field(default_factory=list)
    debug_info: List[Any] = field(default_factory=list)
    error: str = ""
    final_failed_receivers: List[Any] = field(default_factory=list)
    final_error: str = ""


def _is_retryable_error(error: Exception) -> bool:
    """判断异常是否为临时可重试错误。"""
    status_code = getattr(error, "status_code", None)
    if isinstance(status_code, int):
        return status_code >= 500 or status_code == 429
    result = getattr(error, "result", None)
    if isinstance(result, dict):
        code = result.get("code")
        try:
            code_int = int(code)
        except (TypeError, ValueError):
            code_int = None
        if code_int is not None:
            return code_int >= 500 or code_int == 429
    return not isinstance(error, (TypeError, ValueError, KeyError))


def _mask_error(error: Exception, secrets: List[str] = None) -> str:
    """脱敏发送错误信息。"""
    message = str(error)
    for secret in secrets or []:
        if secret:
            message = message.replace(secret, "******")
    return message


def _extract_response_failure(response: Any) -> tuple:
    """从 CMSI 部分成功响应中提取失败接收人与失败数量；无失败明细时返回空。"""
    if not isinstance(response, dict):
        return [], 0
    data = response.get("data")
    if not isinstance(data, dict):
        return [], 0
    raw_failed = data.get("failed")
    failed_receivers = list(raw_failed) if isinstance(raw_failed, list) else []
    failed_count = 0
    summary = data.get("summary")
    if isinstance(summary, dict):
        try:
            failed_count = int(summary.get("failed") or 0)
        except (TypeError, ValueError):
            failed_count = 0
    if failed_count <= 0 and failed_receivers:
        failed_count = len(failed_receivers)
    return failed_receivers, failed_count


def _call_api(
    api_func: Callable,
    params: Dict[str, Any],
    receivers: List[Any],
    secrets: List[str] = None,
) -> ChannelSendResult:
    """调用外部发送接口并统一转换结果。"""
    try:
        response = api_func(**params)
        failed_receivers, failed_count = _extract_response_failure(response)
        if failed_receivers or failed_count > 0:
            message = f"部分接收人发送失败: failed={failed_receivers or failed_count}"
            return ChannelSendResult(
                success=False,
                retryable=bool(failed_receivers),
                failed_receivers=failed_receivers,
                debug_info=[
                    response,
                    {
                        "error": message,
                        "error_type": "PartialSendFailure",
                        "failed_receivers": failed_receivers,
                        "failed_count": failed_count,
                    },
                ],
                error=message,
            )
        return ChannelSendResult(success=True, debug_info=[response])
    except Exception as error:  # NOCC:broad-except(外部发送异常需转为任务结果)
        message = _mask_error(error, secrets)
        logger.warning("[NoticeChannelSendFailed] error=%s", message)
        return ChannelSendResult(
            success=False,
            retryable=_is_retryable_error(error),
            failed_receivers=list(receivers),
            debug_info=[{"error": message, "error_type": type(error).__name__}],
            error=message,
        )


def _tof4_auth_payload() -> dict:
    """构建 TOF 鉴权参数。"""
    return {
        "tof4_paasid": getattr(settings, "TOF4_PAASID", "") or settings.APP_CODE,
        "tof4_token": getattr(settings, "TOF4_TOKEN", ""),
    }


def _registration_cache_keys(bot_key: str) -> tuple:
    """生成企微机器人注册缓存与锁的 Key。"""
    digest = hashlib.sha256(bot_key.encode("utf-8")).hexdigest()
    return (
        f"notice:wecom_group:sender:registered:{digest}",
        f"notice:wecom_group:sender:register_lock:{digest}",
    )


def _is_wecom_sender_unregistered(error: Exception) -> bool:
    """判断是否为企微群机器人发件人未登记错误。"""
    message = str(error)
    result = getattr(error, "result", None)
    if isinstance(result, dict):
        message = f"{message} {result}"
    return "10026" in message or "发送人未登记" in message


def _clear_sender_registration_cache(bot_key: str) -> None:
    registered_key, _ = _registration_cache_keys(bot_key)
    cache.delete(registered_key)


def ensure_wecom_sender_registered(bot_key: str) -> None:
    """确保企微群机器人只注册一次。"""
    registered_key, lock_key = _registration_cache_keys(bot_key)
    if cache.get(registered_key):
        return
    register_lock = CacheLock(lock_key)
    if register_lock.locked:
        raise RuntimeError("企业微信群机器人正在注册，请稍后重试")
    try:
        if cache.get(registered_key):
            return
        api.bk_cmsi.new_wecom_sender(
            **_tof4_auth_payload(),
            type="robot",
            sender=bot_key,
        )
        cache.set(registered_key, 1, timeout=None)
    finally:
        register_lock.release()


def _record_wecom_group_error(group_id: Any, chat_id: str, message: str) -> None:
    """回写企微群发送失败原因。"""
    if not group_id:
        return
    try:
        with transaction.atomic():
            group = NoticeGroup.objects.select_for_update().filter(group_id=int(group_id)).first()
            if not group:
                return
            updated = False
            groups = [dict(item) if isinstance(item, dict) else item for item in (group.wecom_groups or [])]
            for item in groups:
                if isinstance(item, dict) and str(item.get("chat_id")) == str(chat_id):
                    item["last_error"] = message[:500]
                    updated = True
            if updated:
                group.wecom_groups = groups
                group.save(update_fields=["wecom_groups", "updated_at", "updated_by"])
    except Exception as error:  # NOCC:broad-except(回写失败不影响主发送结果)
        logger.warning("[NoticeWecomGroupErrorSaveFailed] group_id=%s chat_id=%s error=%s", group_id, chat_id, error)


def _normalize_group_target(receiver: Any) -> tuple:
    """解析企微群接收目标。"""
    if not isinstance(receiver, dict):
        return "", "", None
    chat_id = str(receiver.get("chat_id") or receiver.get("value") or "")
    bot_key = receiver.get("bot_key") or receiver.get("sender") or ""
    group_id = receiver.get("group_id")
    if not bot_key:
        return chat_id, "", group_id
    return chat_id, str(bot_key), group_id


def _send_wecom_group(receivers: List[Any], body: str) -> ChannelSendResult:
    """发送企业微信群机器人消息。"""
    failed = []
    debug_info = []
    retryable = False
    errors = []
    if len((body or "").encode("utf-8")) > 4096:
        return ChannelSendResult(
            success=False,
            retryable=False,
            failed_receivers=list(receivers),
            debug_info=[{"error": "企业微信群消息超过4096字节"}],
            error="企业微信群消息超过4096字节",
        )
    for receiver in receivers:
        chat_id, bot_key, group_id = _normalize_group_target(receiver)
        if not chat_id or not bot_key:
            failed.append(receiver)
            errors.append("企业微信群缺少 chat_id 或 bot_key")
            debug_info.append({"error": "企业微信群缺少 chat_id 或 bot_key", "chat_id": chat_id})
            continue
        if not is_wecom_group_enabled():
            failed.append(receiver)
            errors.append("企业微信群通知未启用")
            debug_info.append({"error": "企业微信群通知未启用", "chat_id": chat_id})
            continue
        try:
            ensure_wecom_sender_registered(bot_key)
            response = api.bk_cmsi.send_wecom_robot(
                sender=bot_key,
                group_receiver=[chat_id],
                type="markdown",
                markdown={"content": body or "", "at_short_name": False},
            )
            debug_info.append(response)
        except Exception as error:  # NOCC:broad-except(群发送失败需逐群记录)
            message = _mask_error(error, [bot_key])
            failed.append(receiver)
            errors.append(message)
            if _is_wecom_sender_unregistered(error):
                _clear_sender_registration_cache(bot_key)
            if _is_retryable_error(error):
                retryable = True
            _record_wecom_group_error(group_id, chat_id, message)
            debug_info.append({"error": message, "chat_id": chat_id, "error_type": type(error).__name__})
    return ChannelSendResult(
        success=not failed,
        retryable=retryable if failed else False,
        failed_receivers=failed,
        debug_info=debug_info,
        error="; ".join(errors),
    )


def _send_mail(receivers: List[str], title: str, body: str) -> ChannelSendResult:
    """按内部/外部邮箱拆分发送邮件，临时失败与最终失败分别记录。"""
    internal = [item for item in receivers if "@" not in str(item)]
    external = [item for item in receivers if "@" in str(item)]
    debug_info = []
    retryable_failed = []
    final_failed = []
    final_errors = []
    errors = []
    has_failure = False
    if internal:
        result = _call_api(
            api.bk_cmsi.send_mail,
            {"receiver__username": internal, "title": title or "", "content": body or ""},
            internal,
        )
        debug_info.extend(result.debug_info)
        if not result.success:
            has_failure = True
            errors.append(result.error)
            if result.retryable and result.failed_receivers:
                retryable_failed.extend(result.failed_receivers)
            else:
                final_failed.extend(result.failed_receivers)
                final_errors.append(result.error)
    if external:
        if not is_external_email_enabled():
            has_failure = True
            final_failed.extend(external)
            final_errors.append("外部邮箱通知未启用")
            errors.append("外部邮箱通知未启用")
            debug_info.append({"error": "外部邮箱通知未启用", "receivers": external})
        else:
            result = _call_api(
                api.bk_tof.send_mail,
                {
                    "send_way": "tof4",
                    "sender": getattr(settings, "TOF_MAIL_SENDER", "blueking@tencent.com"),
                    "receiver": external,
                    "title": title or "",
                    "content": body or "",
                    "body_format": "Html",
                    "email_type": "SEND_TO_INTERNET",
                    "priority": "Normal",
                },
                external,
            )
            debug_info.extend(result.debug_info)
            if not result.success:
                has_failure = True
                errors.append(result.error)
                if result.retryable and result.failed_receivers:
                    retryable_failed.extend(result.failed_receivers)
                else:
                    final_failed.extend(result.failed_receivers)
                    final_errors.append(result.error)
    if final_errors:
        debug_info.append(
            {
                "error": "; ".join(final_errors),
                "error_type": "FinalPartialFailure",
                "failed_receivers": final_failed,
            }
        )
    retryable = bool(retryable_failed)
    return ChannelSendResult(
        success=not has_failure,
        retryable=retryable,
        failed_receivers=retryable_failed if retryable else final_failed,
        debug_info=debug_info,
        error="; ".join(errors),
        final_failed_receivers=final_failed,
        final_error="; ".join(final_errors),
    )


def send_channel_batch(
    channel: str,
    receivers: List[Any],
    title: str,
    body: str,
) -> ChannelSendResult:
    """按渠道发送新链路通知批次。"""
    if not receivers:
        return ChannelSendResult(
            success=False,
            retryable=False,
            failed_receivers=[],
            debug_info=[{"error": "无接收人"}],
            error="无接收人",
        )
    if channel == MsgType.RTX.value:
        return _call_api(
            api.bk_cmsi.send_rtx,
            {"title": title or "", "receiver__username": receivers, "content": body or ""},
            receivers,
        )
    if channel == MsgType.MAIL.value:
        return _send_mail([str(item) for item in receivers], title, body)
    if channel == MsgType.SMS.value:
        return _call_api(
            api.bk_cmsi.send_msg,
            {
                "msg_type": MsgType.SMS.value,
                "receiver__username": receivers,
                "title": title or "",
                "content": body or "",
            },
            receivers,
        )
    if channel == MsgType.VOICE.value:
        return _call_api(
            api.bk_cmsi.send_voice,
            {"auto_read_message": body or title or "", "receiver__username": receivers},
            receivers,
        )
    if channel == MsgType.WECOM_GROUP.value:
        return _send_wecom_group(receivers, body)
    return ChannelSendResult(
        success=False,
        retryable=False,
        failed_receivers=list(receivers),
        debug_info=[{"error": f"不支持的渠道: {channel}"}],
        error=f"不支持的渠道: {channel}",
    )
