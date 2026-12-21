# -*- coding: utf-8 -*-
from django.conf import settings

IAM_PERMISSION_BACKEND_V3 = "v3"
IAM_PERMISSION_BACKEND_V4 = "v4"


class CallbackAuthUnavailable(RuntimeError):
    """无法读取资源回调凭据，区别于请求凭据不匹配。"""


def get_iam_permission_backend() -> str:
    """Return the configured IAM backend, defaulting unknown values to V3 semantics."""
    backend = getattr(settings, "IAM_PERMISSION_BACKEND", IAM_PERMISSION_BACKEND_V3)
    if backend == IAM_PERMISSION_BACKEND_V4:
        return IAM_PERMISSION_BACKEND_V4
    return IAM_PERMISSION_BACKEND_V3


def is_iam_v4_backend() -> bool:
    """Whether the request path should use IAM V4 as the active permission backend."""
    return get_iam_permission_backend() == IAM_PERMISSION_BACKEND_V4


def is_iam_v3_backend() -> bool:
    """Whether the request path should use IAM V3 as the active permission backend."""
    return get_iam_permission_backend() == IAM_PERMISSION_BACKEND_V3


def get_iam_v4_callback_url() -> str:
    """只信任部署配置。未指定完整地址时沿用标准资源回调路径。"""
    if settings.IAM_V4_CALLBACK_URL:
        return settings.IAM_V4_CALLBACK_URL
    host = (settings.BK_IAM_RESOURCE_API_HOST or "").strip().rstrip("/")
    return f"{host}/api/v1/iam/resources/" if host else ""
