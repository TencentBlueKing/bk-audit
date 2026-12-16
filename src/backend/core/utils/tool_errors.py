"""API 工具的上游错误提示。平台自身错误继续使用 DRF 异常处理。"""
import re

from django.conf import settings
from django.utils.translation import gettext

from core.redacted_log import redact_free_text
from core.sensitive import MIN_REDACT_LENGTH, REDACTED, scrub


def upstream_failed(status, result):
    """正常 JSON 可以包含 code 或 result。仅兼容明确声明失败且带错误码的旧信封。"""
    if not 200 <= status < 300:
        return True
    return (
        isinstance(result, dict)
        and result.get("result") is False
        and type(result.get("code")) in (str, int)
        and str(result["code"]).strip() not in ("", "0")
        and isinstance(result.get("message"), str)
    )


def safe_error_text(value, secrets=()):
    """只提取业务短句，避免把 HTML 错误页或请求凭据交给界面。"""
    if not isinstance(value, str) or re.search(r"<[!/?a-zA-Z]", value):
        return ""
    # 短数字任务 ID 仅在完整值或带标签时处理，避免误伤状态码、日期和数量。
    value = REDACTED if value in secrets else scrub(value, extra_values=secrets)
    for secret in secrets:
        if secret and not secret.isdecimal() and len(secret) < MIN_REDACT_LENGTH:
            value = value.replace(secret, REDACTED)
    value = re.sub(r"(?i)\b(?:bearer|basic)\s+\S+|\btask[ _-]?id\s*[:=]\s*\S+", REDACTED, value)
    value = redact_free_text(value)
    return " ".join(value.split())[: settings.API_TOOL_EXECUTE_DEFAULT_MAX_RETURN_CHAR]


def upstream_error(result, status=None, stage=None, secrets=()):
    """失败已由 HTTP 或业务状态确认，按上游协议提取文案，不转发错误码。"""
    if isinstance(result, dict):
        error = result.get("error")
        nested = error.get("message") if isinstance(error, dict) else None
        for value in (nested, result.get("message"), result.get("detail"), result.get("msg")):
            message = safe_error_text(value, secrets)
            if message and message != REDACTED:
                return message
    if stage == "poll" and status == 404:
        return gettext("轮询接口返回 404，请检查任务 ID 及轮询地址")
    if stage and status and not 200 <= status < 300:
        label = gettext("轮询") if stage == "poll" else gettext("提交")
        return gettext("%(stage)s接口返回 %(status)s，请检查接口配置或联系场景管理员") % {"stage": label, "status": status}
    if status == 403:
        return gettext("无数据权限，请联系场景管理员")
    if status == 400:
        return gettext("参数异常，联系场景管理员")
    if status == 500:
        return gettext("请求异常，联系场景管理员")
    return gettext("调用接口错误，请联系场景管理员")
