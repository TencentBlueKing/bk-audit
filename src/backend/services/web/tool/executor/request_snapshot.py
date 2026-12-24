"""只保护后台排查用的请求副本，不改写上游响应。"""
from werkzeug.http import parse_dict_header

from core.sensitive import REDACTED, scrub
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


def _configured_credentials(auth_config):
    config = auth_config.get("config") or {}
    return {config[key] for key in ("bk_app_secret", "app_secret", "secret_id", "secret_key") if config.get(key)}


def _request_credentials(request, auth_config):
    """收集请求中实际使用的凭据，防止其他参数重复携带认证值。"""
    fields = set(_CREDENTIAL_FIELDS)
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
                fields.add(name)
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


def protect_request(params, request, auth_config):
    fields, credentials = _request_credentials(request, auth_config)

    def protect(value):
        if isinstance(value, dict):
            return {key: REDACTED if key.lower() in fields else protect(item) for key, item in value.items()}
        if isinstance(value, list):
            return [protect(item) for item in value]
        if isinstance(value, str):
            return REDACTED if value in credentials else scrub(value, extra_values=credentials)
        return value

    return protect(params)
