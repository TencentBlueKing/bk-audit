"""发送 API 工具请求，限制同步重定向的目标源。"""
from urllib.parse import urldefrag, urljoin

import requests
from django.conf import settings
from django.utils.translation import gettext
from opentelemetry.instrumentation.utils import suppress_http_instrumentation
from requests.sessions import SessionRedirectMixin
from urllib3.util import parse_url

from services.web.tool.constants import api_request_origin


def _validate_redirect(response, **kwargs):
    try:
        location = SessionRedirectMixin().get_redirect_target(response)
        if not location:
            return
        # 比较实际传输层解析出的源，片段不随 HTTP 请求发送。
        destination = parse_url(urljoin(response.url, location)).url
        if api_request_origin(urldefrag(response.url).url) == api_request_origin(urldefrag(destination).url):
            return
    except (ValueError, requests.RequestException):
        pass
    response.close()
    raise requests.RequestException(gettext("上游接口重定向目标必须与请求地址同源"))


def send_api_request(request, *, stream=False, timeout=None, allow_redirects=False):
    hooks = {"response": _validate_redirect} if allow_redirects else None
    # 路径或查询参数可能含用户输入和上游任务 ID，跳过通用 HTTP 采集。
    with suppress_http_instrumentation():
        return requests.request(
            **request,
            timeout=timeout if timeout is not None else settings.API_TOOL_EXECUTE_DEFAULT_TIMEOUT,
            stream=stream,
            allow_redirects=allow_redirects,
            hooks=hooks,
        )
