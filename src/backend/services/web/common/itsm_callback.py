# -*- coding: utf-8 -*-
"""ITSM 审批回调统一验证：来源校验、常量时间令牌比较、服务端回查工单三步缺一不可。"""

import hmac

from bk_resource import api
from blueapps.utils.logger import logger
from django.conf import settings

from core.utils.tools import get_app_info
from services.web.scene.constants import ITSMV4TicketStatus
from services.web.scene.permission import _extract_reject_reason_from_logs


class ItsmCallbackError(Exception):
    """审批回调验证失败。消息仅用于内部日志，不包含令牌等敏感信息。"""


def verify_callback_token(stored_token: str, provided_token: str) -> bool:
    """常量时间比较回调令牌；本地令牌为空（已作废）或回调未携带令牌直接拒绝。"""

    stored = str(stored_token or "")
    provided = str(provided_token or "")
    if not stored or not provided:
        return False
    return hmac.compare_digest(stored.encode("utf-8"), provided.encode("utf-8"))


def _verify_source_app() -> None:
    """校验回调来源应用必须为 ITSM；DEVELOP 环境沿用 get_app_info 的本地放行约定。"""

    if settings.RUN_MODE == "DEVELOP":
        return
    try:
        app = get_app_info()
    except Exception as exc:  # pylint: disable=broad-except
        raise ItsmCallbackError("invalid source app") from exc
    expected = (getattr(settings, "BK_ITSM_APP_CODE", "") or "").strip()
    actual = str(getattr(app, "bk_app_code", "") or "")
    if not expected or actual != expected:
        raise ItsmCallbackError("invalid source app")


def _normalize_status(detail: dict) -> str:
    raw = detail.get("status")
    if raw in (None, ""):
        raw = detail.get("current_status")
    if isinstance(raw, dict):
        raw = raw.get("key") or raw.get("id") or raw.get("value") or raw.get("status") or ""
    return str(raw or "").strip().lower()


def _resolve_approve_result(detail: dict, status: str, items: list):
    """明细给出 approve_result 时以其为准；缺失时按日志审批节点推断，无审批节点保持未知。"""

    raw = detail.get("approve_result")
    if raw is not None:
        return bool(raw)
    if status == ITSMV4TicketStatus.TERMINATION:
        return False
    for item in items:
        if isinstance(item, dict) and item.get("activity_type") == "APPROVE_TASK":
            return item.get("action") == "approve"
    return None


def _latest_approval_event(items: list) -> tuple:
    """取最近一次审批动作（approve / refuse / terminate）及其操作人。"""

    for item in reversed(items):
        if not isinstance(item, dict):
            continue
        action = item.get("action")
        if action in ("approve", "refuse", "terminate"):
            return action, str(item.get("operator") or "").strip()
    return "", ""


def _fetch_ticket_detail(ticket_id: str) -> dict:
    try:
        detail = api.bk_itsm_v4.ticket_detail(id=ticket_id)
    except Exception as exc:  # pylint: disable=broad-except
        logger.exception("[ItsmCallback] ticket_detail failed, ticket_id=%s", ticket_id)
        raise ItsmCallbackError("ticket query failed") from exc
    if not isinstance(detail, dict) or not detail:
        raise ItsmCallbackError("ticket not found")
    returned_id = str(detail.get("id") or "")
    if returned_id and returned_id != str(ticket_id):
        raise ItsmCallbackError("ticket id mismatch")
    return detail


def _fetch_ticket_logs(ticket_id: str) -> dict:
    try:
        logs = api.bk_itsm_v4.ticket_logs(ticket_id=ticket_id)
    except Exception as exc:  # pylint: disable=broad-except
        logger.exception("[ItsmCallback] ticket_logs failed, ticket_id=%s", ticket_id)
        raise ItsmCallbackError("ticket logs query failed") from exc
    if not isinstance(logs, dict):
        raise ItsmCallbackError("invalid ticket logs")
    items = logs.get("items") or []
    if not isinstance(items, list):
        raise ItsmCallbackError("invalid ticket logs")
    return logs


def _query_itsm_ticket(ticket_id: str, approver_allowed) -> dict:
    """以服务端凭证回查 ITSM 工单详情与日志，构造权威工单并校验批准审批人。"""

    detail = _fetch_ticket_detail(ticket_id)
    logs = _fetch_ticket_logs(ticket_id)
    items = logs.get("items") or []

    status = _normalize_status(detail)
    approve_result = _resolve_approve_result(detail, status, items)
    latest_action, operator = _latest_approval_event(items)

    approved = status == ITSMV4TicketStatus.FINISHED and approve_result is True
    if approved:
        if latest_action != "approve" or not operator:
            raise ItsmCallbackError("missing approver")
        try:
            allowed = bool(approver_allowed(operator))
        except Exception as exc:  # pylint: disable=broad-except
            logger.exception("[ItsmCallback] approver check failed, ticket_id=%s", ticket_id)
            raise ItsmCallbackError("approver check failed") from exc
        if not allowed:
            raise ItsmCallbackError("invalid approver")

    terminal_rejected = status == ITSMV4TicketStatus.TERMINATION or (
        status == ITSMV4TicketStatus.FINISHED and approve_result is False
    )
    return {
        "id": str(ticket_id),
        "sn": detail.get("sn") or "",
        "frontend_url": detail.get("frontend_url") or "",
        "status": status,
        "approve_result": approve_result,
        "comment": _extract_reject_reason_from_logs(logs) if terminal_rejected else "",
        "operator": operator,
        "current_processors": detail.get("current_processors") or [],
        "current_steps": detail.get("current_steps") or [],
    }


def verify_itsm_callback(*, ticket_id: str, callback_token: str, stored_token: str, approver_allowed) -> dict:
    """审批回调三步统一验证。

    1. 来源应用必须是 ITSM（settings.BK_ITSM_APP_CODE）；
    2. 常量时间比较本地令牌与回调令牌，本地令牌为空视为已作废；
    3. 以服务端凭证回查 ITSM 工单详情与日志，批准时校验真实审批人合法。
    通过返回回查得到的权威工单；任一步失败抛 ItsmCallbackError。
    """

    _verify_source_app()
    if not verify_callback_token(stored_token, callback_token):
        raise ItsmCallbackError("invalid token")
    return _query_itsm_ticket(ticket_id, approver_allowed)
