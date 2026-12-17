"""以单次、无重定向的 SDK 会话检查依赖。"""

import json
from collections import Counter
from urllib.parse import urlsplit

from bk_resource.contrib.api import APIResource
from django.conf import settings
from requests import Session

from api.bk_base_v4 import default as bk
from api.bk_itsm_v4.default import BKITSMV4
from api.bk_sops.default import BKSOps
from core.tenant import TENANT_ID_HEADER

from .diagnostics import (
    error_fields,
    gateway_reason,
    identifier,
    inspect_result,
    obj,
    safe_url,
    valid_route,
)

LABELS = {
    "OK": "通过",
    "MISSING": "缺失",
    "MISMATCH": "不一致",
    "NA": "不适用",
    "BROWSER_REQUIRED": "需浏览器",
    "SKIPPED": "跳过",
    "LOCAL_ONLY": "仅本地组包",
    "INFO": "样本",
    "OBSERVE": "人工确认",
    "FAILED": "失败",
    "BLOCKED": "已拦截",
    "UNEXPECTED_DATA": "返回不符合预期",
}
NON_ERRORS = {"OK", "INFO", "OBSERVE", "SKIPPED", "BROWSER_REQUIRED", "NA", "LOCAL_ONLY"}


REASONS = {
    "NO_TEST_SAMPLE": "无可用样本",
    "CURRENT_USER": "需浏览器登录后确认",
    "NO_TENANT_ADMIN": "未取得租户管理员身份",
    "NO_LOCAL_PLUGIN": "未找到本地插件登记",
    "NO_LOCAL_REF": "缺少本地资源引用",
    "REF_MISMATCH": "资源类型、租户或标识不匹配",
    "UNVERIFIED_DATA_ID": "数据源未核实，不查尾部日志",
    "GET_MAY_CREATE_DEFAULT_CONFIG": "该查询可能创建默认配置，未请求",
    "NO_BATCH_JOB_SAMPLE": "无批任务样本",
    "MISSING_ITSM_SYSTEM_ID": "缺少 ITSM 系统标识",
    "MISSING_SCENE_WORKFLOW_KEY": "缺少场景审批流程标识",
    "CROSS_TENANT_FORBIDDEN": "跨租户访问被拒绝",
    "USER_AUTH_REQUIRED": "需要用户认证",
    "GATEWAY_ROUTE_NOT_FOUND": "网关未找到该路由",
    "PERMISSION_DENIED": "权限不足",
    "UNAUTHENTICATED": "身份认证失败",
    "TRANSPORT_ERROR": "网络请求失败",
    "SDK_RESPONSE_PARSE_ERROR": "返回格式不符合接口约定",
    "SDK_BEFORE_SEND_ERROR": "请求组装失败",
    "LOCAL_CHECK_ERROR": "本地检查错误",
    "API_ERROR": "接口返回失败",
    "UNEXPECTED_GATEWAY_METHOD_OR_PATH": "网关方法或路径不符合预期",
}


class Probe:
    def __init__(self, stdout, report):
        self.stdout = stdout
        self.report = report
        self.results = Counter()
        self.admin = None

    def emit(self, case, status, **evidence):
        self.results[status] += 1

        if self.report:
            print(
                json.dumps(dict(case=case, status=status, **evidence), ensure_ascii=False), file=self.report, flush=True
            )
        reason = evidence.get("reason")
        detail = evidence.get("detail") or REASONS.get(reason, reason) or ""
        if status not in NON_ERRORS:
            detail += " " + " ".join(
                f"{key}={evidence[key]}"
                for key in (
                    "http",
                    "code",
                    "message",
                    "error_detail",
                    "request_id",
                    "trace_id",
                    "error_type",
                    "phase",
                    "state",
                    "host_count",
                    "count",
                    "token_present",
                    "tenant_header_matches",
                )
                if evidence.get(key) is not None
            )
            detail += " " + (evidence.get("url") or evidence.get("planned_url") or "")
        self.stdout.write(f"[{LABELS[status]}] {case} {detail}".rstrip() + "\n")

    def _call(
        self,
        case,
        resource,
        params,
        route=None,
        *,
        method="GET",
        action=None,
        actor="application_admin",
        tenant=None,
        skip=None,
        check=None,
    ):
        # 即使缺少样本，也输出当前镜像计算出的路径（保留参数占位符）。
        tenant = settings.BK_TENANT_ID if tenant is None else tenant
        base = resource.base_url.rstrip("/")
        template = resource.action
        fields = dict(method=method, planned_url=None, tenant_header_expected=tenant, actor_expected=actor)
        try:
            planned = resource.build_url(dict(params or {})) if params is not None else f"{base}/{template.lstrip('/')}"
            fields["planned_url"], redacted = safe_url(planned)
            target = urlsplit(planned)
        except (KeyError, TypeError, ValueError):
            self.emit(case, "BLOCKED", **fields, reason="INVALID_ROUTE_CONFIG")
            return None
        if (
            not fields["planned_url"]
            or redacted
            or target.scheme != "https"
            or not planned.startswith(base + "/")
            or any(segment in (".", "..") for segment in target.path.split("/"))
            or not valid_route(method, target.path, route)
            or resource.method != method
            or (action is not None and template != action)
        ):
            reason = (
                "MISSING_SYSTEM_PREFIX_CHECK_BACKEND_IMAGE"
                if route == "system" and "/prod/v4/" in target.path
                else "UNEXPECTED_GATEWAY_METHOD_OR_PATH"
            )
            if route == "legacy" and "/prod/system/v4/" in target.path:
                reason = "UNEXPECTED_SYSTEM_PREFIX_CHECK_BACKEND_IMAGE"
            self.emit(case, "BLOCKED", **fields, reason=reason)
            return None
        if skip or params is None or (actor == "application_admin" and not self.admin):
            self.emit(
                case, "SKIPPED", **fields, reason=skip or ("NO_TEST_SAMPLE" if params is None else "NO_TENANT_ADMIN")
            )
            return None

        observed = {}
        admin = self.admin
        # 只在本次资源实例上使用已核对的虚拟用户，避免 SDK 在组包时隐式查询管理员。
        resource.resolve_admin_username = lambda tenant_id: admin if tenant_id == settings.BK_TENANT_ID else None

        class ReadOnlySession(Session):
            def send(self, request, **kwargs):
                url = urlsplit(request.url)
                try:
                    auth = json.loads(request.headers.get("X-Bkapi-Authorization", "{}"))
                except (TypeError, ValueError):
                    auth = {}
                if not isinstance(auth, dict):
                    auth = {}
                actual_actor = (
                    "application_admin"
                    if admin and auth.get("bk_username") == admin
                    else ("other_user" if auth.get("bk_username") else "application")
                )
                if observed:
                    raise RuntimeError("probe disallows repeated outbound requests")
                output_url, redacted_query = safe_url(request.url)
                observed.update(
                    url=output_url,
                    url_query_redacted=redacted_query,
                    tenant_header=identifier(request.headers.get(TENANT_ID_HEADER)),
                    actor=actual_actor,
                    auth_app_code=identifier(auth.get("bk_app_code")),
                    system_token_present=bool(request.headers.get("SYSTEM-TOKEN")),
                )
                if (
                    request.method != method
                    or (url.scheme, url.netloc, url.path) != (target.scheme, target.netloc, target.path)
                    or observed["tenant_header"] != tenant
                    or actual_actor != actor
                    or not auth.get("bk_app_code")
                    or not auth.get("bk_app_secret")
                    or request.headers.get("Cookie")
                    or any(auth.get(k) for k in ("access_token", "bk_token", "bk_ticket"))
                ):
                    observed["reason"] = "BLOCKED_OUTBOUND_TARGET_OR_IDENTITY"
                    raise RuntimeError("outbound guard rejected request")
                try:
                    response = super().send(
                        request, **{**kwargs, "allow_redirects": False, "verify": True, "timeout": (4, 12)}
                    )
                except Exception as exc:
                    observed.update(reason="TRANSPORT_ERROR", transport_error=type(exc).__name__)
                    raise
                try:
                    body = response.json()
                except ValueError:
                    body = None
                envelope = body if isinstance(body, dict) else {}
                error = envelope.get("error")
                code = identifier((error.get("code") if isinstance(error, dict) else None) or envelope.get("code"))
                observed.update(
                    http=response.status_code,
                    code=code,
                    result=envelope.get("result") if type(envelope.get("result")) is bool else None,
                    request_id=identifier(
                        envelope.get("request_id")
                        or response.headers.get("X-Bkapi-Request-Id")
                        or response.headers.get("X-Request-Id")
                    ),
                    trace_id=identifier(envelope.get("trace_id") or response.headers.get("X-Bkapi-Trace-Id")),
                    reason=gateway_reason(response.status_code, code, envelope)
                    or ("NON_JSON_RESPONSE" if body is None else None),
                )
                if route == "iam_readonly" and (not isinstance(body, dict) or "data" not in body or bool(error)):
                    observed["reason"] = observed.get("reason") or "SDK_RESPONSE_PARSE_ERROR"
                if observed["reason"]:
                    observed.update(error_fields(envelope))
                elif case.startswith(("user.", "cmsi.")):
                    # 区分直接返回列表/对象和 SDK 要求的 data 包装，不记录用户数据。
                    observed["response_type"] = type(body).__name__
                    observed["has_data_envelope"] = "data" in envelope
                return response

        try:
            with ReadOnlySession() as session:
                session.trust_env = False
                resource.session = session
                data = resource.validate_request_data(dict(params))
                # 不走 CacheResource.request；ITSM、SOPS 还需绕过写入限流计数的包装层。
                if isinstance(resource, (BKITSMV4, BKSOps)):
                    value = APIResource.perform_request(resource, data)
                else:
                    value = resource.perform_request(data)
                if check == "admin":
                    row = obj(value[0]) if isinstance(value, list) and value else {}
                    value = identifier(row.get("bk_username") or row.get("username"))
        except Exception as exc:
            if not observed.get("reason"):
                observed["reason"] = "SDK_RESPONSE_PARSE_ERROR" if observed.get("http") else "SDK_BEFORE_SEND_ERROR"
            self.emit(case, "FAILED", **fields, **observed, error_type=type(exc).__name__)
            return None
        if not observed.get("http") or observed.get("reason"):
            self.emit(case, "FAILED", **fields, **observed)
            return None
        ok, evidence = inspect_result(check, value)
        self.emit(case, "OK" if ok else "UNEXPECTED_DATA", **fields, **observed, **evidence)
        return value if ok else None

    def call(self, case, resource, params, **kwargs):
        try:
            return self._call(case, resource, params, **kwargs)
        except Exception as exc:
            self.emit(case, "FAILED", error_type=type(exc).__name__, reason="LOCAL_CHECK_ERROR")
            return None

    def bk(self, case, resource, params, **kwargs):
        return self.call("bkbase." + case, resource, params, route="system", **kwargs)

    def resource(self, case, kind, ref):

        classes = {
            "DataId": bk.DataIdGet,
            "ResultTable": bk.ResultTableResourceGet,
            "DataSource": bk.DataSourceGet,
            "DataConn": bk.DataConnGet,
            "Clean": bk.CleanGet,
            "DataStorage": bk.DataStorageGet,
            "Flow": bk.FlowGet,
        }
        if not ref:
            self.emit(case, "MISSING", reason="NO_LOCAL_REF")
            return
        if (
            obj(ref).get("tenant") != settings.BK_TENANT_ID
            or ref.get("kind") != kind
            or not all(identifier(ref.get(k)) for k in ("namespace", "name"))
        ):
            self.emit(case, "BLOCKED", reason="REF_MISMATCH")
            return
        params = {key: ref[key] for key in ("namespace", "name", "tenant")}
        legacy = kind in ("DataId", "ResultTable")
        if legacy:
            params.pop("tenant")
        return self.call(case, classes[kind](), params, route="legacy" if legacy else "system", check=ref)
