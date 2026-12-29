"""审计内置资产的本地身份与共享回调路由，不影响 IAM 注册和鉴权身份。"""

from urllib.parse import urlsplit

from django.conf import settings

from apps.meta.constants import SystemSourceTypeEnum
from apps.meta.models import System
from apps.permission.handlers.backends import get_iam_v4_callback_url
from apps.permission.handlers.resource_types import ResourceEnum
from core.tenant import TENANT_ID_HEADER, get_bk_tenant_id, use_multi_tenant_mode

BUILTIN_ASSET_RESOURCE_TYPES = (
    ResourceEnum.RISK,
    ResourceEnum.STRATEGY,
    ResourceEnum.STRATEGY_TAG,
    ResourceEnum.TICKET_PERMISSION,
    ResourceEnum.TICKET_NODE,
    ResourceEnum.MANUAL_EVENT,
)


def get_builtin_asset_system_id() -> str:
    """显式配置只定位本地资产；未配置或空值保持原 IAM 系统 ID。"""
    return (getattr(settings, "BUILTIN_ASSET_SYSTEM_ID", "") or "").strip() or settings.BK_IAM_SYSTEM_ID


def is_audit_asset_system(system_id: str) -> bool:
    """迁移时自有本地 V3、V4 记录可并存，不随六类资产初始化选项改变。"""
    iam_system_id = settings.BK_IAM_SYSTEM_ID
    return system_id in (
        iam_system_id,
        System.build_system_id(SystemSourceTypeEnum.IAM_V4, iam_system_id),
        get_builtin_asset_system_id(),
    )


def _callback_endpoint(url: str) -> tuple[str, str, int | None, str] | None:
    """只解析没有凭据、查询或片段的绝对 HTTP(S) 端点。"""
    try:
        parsed = urlsplit(url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            return None
        if parsed.username is not None or parsed.query or parsed.fragment:
            return None
        return parsed.scheme, parsed.hostname, parsed.port, parsed.path
    except ValueError:
        return None


def asset_callback_tenant_headers(system_id: str, callback_url: str) -> dict:
    """仅向审计自身的已声明实际回调端点传当前实例租户。"""
    if not use_multi_tenant_mode() or not is_audit_asset_system(system_id):
        return {}

    # 数据库里的地址只用于比对，不能用来声明可信端点。
    expected = _callback_endpoint(get_iam_v4_callback_url())
    if expected is not None and _callback_endpoint(callback_url) == expected:
        return {TENANT_ID_HEADER: get_bk_tenant_id()}
    return {}
