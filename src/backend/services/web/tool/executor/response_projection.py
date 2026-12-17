"""在 API 工具结果返回或写入历史前，移除本次请求的凭据回显。"""
from werkzeug.http import parse_dict_header

from core.sensitive import REDACTED, scrub
from core.utils.tool_errors import safe_error_text
from services.web.tool.constants import ApiAuthMethod

_CREDENTIAL_FIELDS = {
    "access_token",
    "api_key",
    "api_secret",
    "app_secret",
    "auth_token",
    "authorization",
    "bk_app_secret",
    "client_secret",
    "id_token",
    "passwd",
    "password",
    "private_key",
    "proxy-authorization",
    "refresh_token",
    "secret_key",
    "signature",
    "token",
    "x-api-key",
    "x-bkapi-authorization",
}
_CREDENTIAL_HEADER_SUFFIXES = (
    "-access",
    "-api-key",
    "-auth",
    "-authorization",
    "-token",
    "-secret",
    "-secret-key",
    "-credential",
    "-certificate",
    "-signature",
)
_OMIT_RESPONSE_VALUE = object()


def _configured_credentials(auth_config):
    config = auth_config.get("config") or {}
    return {config[key] for key in ("bk_app_secret", "app_secret", "secret_id", "secret_key") if config.get(key)}


def request_credentials(request, auth_config):
    """只记录实际发送的认证字段和值，避免按报告的业务字段名打码。"""
    fields = {}
    configured = _configured_credentials(auth_config)
    credentials = set(configured)
    ieop_fields = {"app_code", "operator"} if auth_config.get("method") == ApiAuthMethod.IEOP_AUTH else set()
    for location in ("headers", "params", "json"):
        for key, value in request.get(location, {}).items():
            name = key.lower()
            # 识别常用的自定义认证头，以及直接使用已知密钥的头。
            credential_field = name in _CREDENTIAL_FIELDS or (
                location == "headers"
                and (name.endswith(_CREDENTIAL_HEADER_SUFFIXES) or (isinstance(value, str) and value in configured))
            )
            if credential_field or name in ieop_fields:
                fields.setdefault(name, []).append(value)
            if credential_field and isinstance(value, str) and value:
                credentials.add(value)
                if location == "headers" and name == "authorization":
                    scheme, _, parameters = value.partition(" ")
                    if scheme.lower() in {"basic", "bearer"} and parameters:
                        credentials.add(parameters)
                    elif scheme.lower() == "signature":
                        signature = parse_dict_header(parameters).get("signature")
                        if signature:
                            credentials.add(signature)
    return fields, sorted(credentials, key=len, reverse=True)


def _matches_request_field(fields, key, value):
    return any(type(value) is type(sent) and value == sent for sent in fields.get(key, ()))


def redact_credential_text(value, credentials):
    if value in credentials:
        return REDACTED
    # 额外值的子串替换有长度下限，短凭据仍可按完整值识别。
    return scrub(value, extra_values=credentials)


def public_result(
    payload,
    request,
    auth_config,
    *,
    path=(),
    omit_transport=None,
    failure=False,
    identifiers=(),
    diagnostic=False,
    task_id_path=None,
):
    """统一保护响应中的请求凭据。试调保留字段形状，正式结果可省略传输字段。"""
    auth_fields, credentials = request_credentials(request, auth_config)
    credentials.extend(str(item) for item in identifiers if item is not None)
    pending = []
    id_path = tuple(task_id_path.split(".")) if task_id_path else None

    def project(value, path):
        if omit_transport is not None and omit_transport(path, value):
            return _OMIT_RESPONSE_VALUE
        key = path[-1].lower() if path and isinstance(path[-1], str) else None
        # 错误响应可能回显凭据和任务标识。成功样例仍须保留任务 ID 用于配置轮询。
        if failure or diagnostic:
            if key in _CREDENTIAL_FIELDS or key in ("task_id", "upstream_id"):
                return REDACTED
            # 数字 ID 可能与数量等业务值相同，只按配置路径隐藏。
            if id_path and len(path) == len(id_path) and tuple(map(str, path)) == id_path:
                return REDACTED
            if failure and isinstance(value, str) and (not path or key in ("message", "detail", "msg")):
                return safe_error_text(value, credentials)
        if _matches_request_field(auth_fields, key, value):
            return REDACTED if omit_transport is None else _OMIT_RESPONSE_VALUE
        if isinstance(value, str):
            return redact_credential_text(value, credentials)
        if not isinstance(value, (dict, list)):
            return value
        projected = {} if isinstance(value, dict) else []
        pending.append((value, projected, path))
        return projected

    result = project(payload, path)
    # 用栈复制业务树，数组中被省略的位置保留 null，避免改变业务元素索引。
    while pending:
        value, projected, path = pending.pop()
        if isinstance(value, dict):
            for key, item in value.items():
                child = project(item, (*path, key))
                if child is not _OMIT_RESPONSE_VALUE:
                    projected[key] = child
        else:
            for index, item in enumerate(value):
                child = project(item, (*path, index))
                projected.append(None if child is _OMIT_RESPONSE_VALUE else child)
    return None if result is _OMIT_RESPONSE_VALUE else result
