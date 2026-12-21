"""检查响应契约并提取可安全展示的证据。"""

import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from django.conf import settings

from apps.notice.constants import get_supported_msg_types
from services.web.bkbase.common import parse_namespace_rows

ID = re.compile(r"[A-Za-z0-9_.:-]{1,160}")
PATH = re.compile(r"/[A-Za-z0-9_./{}-]+")
QUERY_KEYS = {"page", "page_size", "limit", "offset", "bk_biz_id", "is_enable", "with_ancestors"}


def obj(value):
    return value if isinstance(value, dict) else {}


def nonblank(value):
    return isinstance(value, str) and bool(value.strip())


def positive_id(value):
    return (type(value) is int and value > 0) or (
        isinstance(value, str) and value.isascii() and value.isdecimal() and bool(value.strip("0"))
    )


def identifier(value):
    value = str(value) if type(value) is int else value
    return value if isinstance(value, str) and ID.fullmatch(value) and value not in (".", "..") else None


def safe_url(value):
    """只保留分页等非敏感参数，用户路径不显示标识。"""
    p = urlsplit(value)
    if p.username or p.password or p.fragment or not p.hostname or not PATH.fullmatch(p.path):
        return None, True
    parts = parse_qsl(p.query, keep_blank_values=True)
    query = [(k, v) for k, v in parts if k in QUERY_KEYS and identifier(v)]
    path = re.sub(r"(/tenant/users/)[^/]+", r"\1{user}", p.path)
    return urlunsplit((p.scheme, p.netloc, path, urlencode(query), "")), len(parts) != len(query)


def error_fields(body):
    # 仅摘取错误文本。包含认证信息、请求体或日志样本的字段整段隐藏。
    error = obj(body.get("error"))
    details = obj(body.get("messages")).get("details")
    values = [body.get("error_detail"), error.get("error_detail")]
    if isinstance(details, list):
        values.extend(obj(d).get("value") for d in details if obj(d).get("key") == "error_detail")
    fields = {
        "message": body.get("message") or error.get("message"),
        "error_detail": "\n".join(v for v in values if nonblank(v)),
    }
    sensitive = (
        r"[{}]|session|credential|signature|secret|token|password|passwd|authorization"
        r"|cookie|bk_ticket|bearer\s|private.key|payload|request.body|api.key|\bkey\s*[:=]|://[^/ ]+@"
    )
    return {
        k: "[REDACTED]" if re.search(sensitive, v, re.I) else " ".join(v.split())[:512]
        for k, v in fields.items()
        if nonblank(v)
    }


def template_sample(templates):
    if isinstance(templates, list):
        return next((str(t["id"]) for t in templates if positive_id(obj(t).get("id"))), None)


def gateway_reason(http, code, body):
    messages = body.get("messages")
    details = messages.get("details") if isinstance(messages, dict) else None
    error = body.get("error")
    fragments = [body.get("message"), error.get("message") if isinstance(error, dict) else None]
    if isinstance(details, list):
        fragments.extend(d.get("value") for d in details if isinstance(d, dict) and d.get("key") == "error_detail")
    message = " ".join(x for x in fragments if isinstance(x, str)).lower()
    if code == "1640401" or "api not found" in message:
        return "GATEWAY_ROUTE_NOT_FOUND"
    if "not verified" in message or "verified user" in message or "user authentication failed" in message:
        return "USER_AUTH_REQUIRED"
    if code == "1640302" or "cross tenant forbidden" in message:
        return "CROSS_TENANT_FORBIDDEN"
    if http == 404:
        return "HTTP_404_LAYER_UNKNOWN"
    if http == 403 or "无权限" in message or "forbidden" in message:
        return "PERMISSION_DENIED"
    if http == 401:
        return "UNAUTHENTICATED"
    if 300 <= http < 400:
        return "REDIRECT_NOT_FOLLOWED"
    if http >= 500:
        return "HTTP_5XX"
    # 业务码不是跨平台统一标准，例如 ITSM V4 正常返回 result=true / code=20000。
    # 路由、HTTP、明确失败仍优先；只有没有明确 result 时才以通用成功码兜底。
    result = body.get("result")
    if not 200 <= http < 300 or result is False or (result is not True and code not in (None, "0", "00", "200")):
        return "API_ERROR"
    return None


def valid_route(method, path, route):
    if method == "POST":
        if route == "system":
            return bool(re.fullmatch(r"/(?:[\w.-]+/)*prod/system/v4/databus/dataset/[\w.-]+/dataset_list_raw/", path))
        if route == "iam_readonly":
            return bool(
                re.fullmatch(
                    r"/(?:[\w.-]+/)*?api/v1/open/rbac/authorization/systems/[\w-]+/"
                    r"(?:auth/|auth-by-resources/|relation/authorized-resources/)",
                    path,
                )
            )
        return route == "legacy" and bool(
            re.fullmatch(r"/(?:[\w.-]+/)*?prod/v4/auth/users/direct_auth_by_resources/", path)
        )
    if method != "GET" or path.rstrip("/").endswith("/data_source/notifies"):
        return False
    if route:
        prefix = "system/" if route == "system" else ""
        if not re.match(rf"/(?:[\w.-]+/)*?prod/{prefix}v4/", path):
            return False
        if "/tenants/" in path and f"/tenants/{settings.BK_TENANT_ID}/" not in path:
            return False
    return True


def inspect_result(check, value):
    if check == "tail":
        valid = isinstance(value, list) and all(isinstance(row, str) for row in value)
        return valid, {"count": len(value) if valid else None}
    payload = obj(value)
    rows = (
        value
        if isinstance(value, list)
        else next((payload[k] for k in ("items", "results", "list", "data") if isinstance(payload.get(k), list)), None)
    )
    info = {"count": len(rows)} if rows is not None else {}
    if check == "dataset_list_raw":
        return isinstance(payload.get("list"), list), info
    if check == "scene_workflow":
        # 审批流程按唯一 key 查启用版本；空列表表示没有可用流程。
        items = payload.get("items")
        return isinstance(items, list) and bool(items) and bool(obj(items[0])), info
    if check == "hosts":
        count = sum(nonblank(host) for group in payload.values() if isinstance(group, list) for host in group)
        return count > 0, {"host_count": count}
    if check in ("token", "callback_token"):
        token = payload.get("bk_data_token") if check == "token" else obj(payload.get("system_info")).get("auth_token")
        return nonblank(token), {"token_present": nonblank(token)}
    if check == "share_permission":
        return payload.get("check_result") is True, {"allowed": payload.get("check_result") is True}
    if check == "admin":
        return bool(identifier(value)), {}
    if check in ("user_departments", "leaders"):
        field = "full_name" if check == "user_departments" else "bk_username"
        return isinstance(value, list) and all(nonblank(obj(r).get(field)) for r in value), info
    if check == "channels":
        enabled = sorted(
            {
                row["type"]
                for row in payload.get("data") or []
                if obj(row).get("type") in get_supported_msg_types() and row.get("is_active", row.get("enabled", False))
            }
        )
        return bool(enabled), {"enabled_supported_channels": enabled}
    if isinstance(check, tuple):
        key, expected = check
        if key == "whitelist_workflow":
            results = payload.get("results")
            return isinstance(results, list) and any(str(obj(item).get("key")) == expected for item in results), info
        if key == "iam_readonly":
            if expected == "authorized":
                return (
                    isinstance(value, list)
                    and all(
                        isinstance(r, dict) and isinstance(r.get("type"), str) and isinstance(r.get("ids"), list)
                        for r in value
                    ),
                    info,
                )
            if expected == "auth":
                return type(payload.get("allowed")) is bool, {
                    "allowed": payload.get("allowed") if type(payload.get("allowed")) is bool else None
                }
            field, ids = expected
            return (
                isinstance(value, list)
                and len(value) == len(ids)
                and all(isinstance(r, dict) and r.get(field) in ids and type(r.get("allowed")) is bool for r in value)
                and {r[field] for r in value} == set(ids),
                info,
            )
        if key == "iam_system":
            return obj(payload.get("system_info")).get("id") == expected, info
        if key == "paas_app":
            return isinstance(value, list) and any(obj(app).get("code") == expected for app in value), info
        if key == "es":
            matched = (
                any(str(obj(obj(row).get("cluster_config")).get("cluster_id")) == str(expected) for row in rows or [])
                if positive_id(expected)
                else False
            )
            return matched, dict(info, expected_cluster=identifier(expected), matched=matched)
        if key == "project":
            projects = parse_namespace_rows(value, settings.BK_TENANT_ID)
            return expected in projects, {"project_found": expected in projects, "count": len(projects)}
        if key == "allowed":
            matches = [r for r in rows or [] if obj(r).get("resource_id") == expected]
            allowed = len(matches) == 1 and matches[0].get("allowed") is True
            return allowed, {"resource_id": expected, "matched": len(matches) == 1, "allowed": allowed}
        return payload.get(key) == expected, {"matched": payload.get(key) == expected}
    if isinstance(check, dict):
        meta, spec = obj(payload.get("metadata")), obj(payload.get("spec"))
        kind = check["kind"]
        match = payload.get("kind") == kind and all(meta.get(k) == check[k] for k in ("tenant", "namespace", "name"))
        phase = identifier(obj(payload.get("status")).get("phase"))
        state = identifier(spec.get("current_status"))
        stopped = str(obj(meta.get("annotations")).get("task_stopped")).lower() == "true"
        if kind in ("Flow", "DataStorage"):
            state = "stopped" if stopped else "running" if phase == "Ok" else None
        ok = match and phase == "Ok" and not stopped
        if kind in ("Clean", "DataSource"):
            ok = ok and str(state).lower() == "running"
        if kind == "DataConn":
            headers = obj(obj(spec.get("conn_info")).get("headers"))
            info["tenant_header_matches"] = any(
                k.lower() == "x-bk-tenant-id" and v == settings.BK_TENANT_ID for k, v in headers.items()
            )
            ok = ok and info["tenant_header_matches"]
        return ok, dict(info, ref_matches=match, phase=phase, state=state)
    return bool(value) if rows is None else True, info
