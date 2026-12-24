"""API 工具的上游错误提示。平台自身错误继续使用 DRF 异常处理。"""
import re

from django.conf import settings
from django.utils.translation import gettext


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


def error_message(value):
    """只限制界面短提示。上游 JSON 正文另行保留，不用网关 HTML 作为提示。"""
    if not isinstance(value, str) or not value.strip() or re.search(r"<[!/?a-zA-Z]", value):
        return ""
    return value[: settings.API_TOOL_EXECUTE_DEFAULT_MAX_RETURN_CHAR]


def upstream_error(result, status=None, stage=None):
    """仅对已经确认的失败提取提示，不将三方错误码映射为审计权限错误。"""
    if isinstance(result, dict):
        error = result.get("error")
        nested = error.get("message") if isinstance(error, dict) else None
        message = error_message(nested) or error_message(result.get("message"))
        if message:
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
