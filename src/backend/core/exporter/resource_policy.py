"""报告 PDF 导出使用的 xhtml2pdf 资源访问策略。

外网地址按 DNS 解析结果放行；非外网地址仅精确白名单与可选 IP/CIDR 范围放行。
策略仅在 PDF 导出路径按需导入，避免普通接口和 Markdown 下载初始化渲染库。
"""

import ipaddress
import os
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from django.conf import settings
from xhtml2pdf.config.resources import ResourceAccessError, ResourceAccessPolicy

_ALLOWED_SCHEMES = frozenset({"", "data", "file", "http", "https"})
_REMOTE_SCHEMES = frozenset({"http", "https"})


def _is_public_address(address) -> bool:
    mapped = getattr(address, "ipv4_mapped", None)
    if mapped is not None:
        address = mapped
    if isinstance(address, ipaddress.IPv6Address):
        if address.sixtofour is not None or address.teredo is not None:
            return False
    return bool(
        address.is_global
        and not (
            address.is_private
            or address.is_loopback
            or address.is_link_local
            or address.is_multicast
            or address.is_reserved
            or address.is_unspecified
        )
    )


def _resolve_default_upload_host() -> str:
    endpoint = getattr(settings, "BKREPO_ENDPOINT_URL", None)
    if endpoint is None:
        endpoint = os.environ.get("BKREPO_ENDPOINT_URL", "")
    endpoint = str(endpoint or "").strip()
    if not endpoint:
        return ""
    try:
        parsed = urlsplit(endpoint if "://" in endpoint else f"//{endpoint}")
        return (parsed.hostname or "").strip().lower().rstrip(".")
    except ValueError:
        return ""


def _normalize_allowed_hosts() -> frozenset[str]:
    raw_hosts = getattr(settings, "REPORT_EXPORT_REMOTE_IMAGE_ALLOWED_HOSTS", frozenset()) or frozenset()
    return frozenset(str(host).strip().lower().rstrip(".") for host in raw_hosts if str(host).strip())


def _parse_allowed_networks() -> tuple:
    raw_cidrs = getattr(settings, "REPORT_EXPORT_REMOTE_IMAGE_INTERNAL_ALLOWED_CIDRS", ()) or ()
    if isinstance(raw_cidrs, str):
        raw_cidrs = raw_cidrs.split(",")
    networks = []
    for item in raw_cidrs:
        value = str(item).strip()
        if not value:
            continue
        try:
            networks.append(ipaddress.ip_network(value, strict=False))
        except ValueError as exc:
            raise ValueError(f"invalid internal allowed cidr: {value!r}") from exc
    return tuple(networks)


def _parse_remote_url(url: str) -> tuple[str, str, int | None] | None:
    try:
        parts = urlsplit(url)
        scheme = parts.scheme.lower()
        port = parts.port
        hostname = parts.hostname
    except ValueError:
        raise ResourceAccessError(f"invalid url: {url[:120]!r}") from None
    if scheme not in _ALLOWED_SCHEMES:
        raise ResourceAccessError(f"scheme {scheme!r} is not allowed: {url[:120]!r}")
    if scheme not in _REMOTE_SCHEMES:
        return None
    if scheme == "http":
        raise ResourceAccessError(f"http scheme is not allowed: {url[:120]!r}")
    host = (hostname or "").strip().lower().rstrip(".")
    if not host:
        raise ResourceAccessError(f"no host to check in {url[:120]!r}")
    return scheme, host, port


def _address_in_networks(address, networks: tuple) -> bool:
    return any(address.version == network.version and address in network for network in networks)


@dataclass(frozen=True)
class ReportResourcePolicy(ResourceAccessPolicy):
    """在 xhtml2pdf 资源策略上增加外网放行与非外网白名单/地址段限制。"""

    internal_allowed_hosts: frozenset[str] = field(default_factory=frozenset)
    internal_allowed_networks: tuple = ()

    def check_url(self, url: str) -> None:
        parsed = _parse_remote_url(url)
        if parsed is None:
            return
        _, host, port = parsed
        if not self.allow_remote:
            raise ResourceAccessError(f"remote resources are not allowed: {url[:120]!r}")
        addresses = self._resolve(host, port, url)
        if not addresses:
            raise ResourceAccessError(f"cannot resolve host {host!r} for {url[:120]!r}")
        if all(_is_public_address(address) for address in addresses):
            return
        if host not in self.internal_allowed_hosts:
            raise ResourceAccessError(f"host {host!r} is not in the allowed hosts")
        if self.internal_allowed_networks and not all(
            _address_in_networks(address, self.internal_allowed_networks) for address in addresses
        ):
            raise ResourceAccessError(f"host {host!r} resolves outside allowed networks")


def build_report_resource_policy(*, allow_remote_images: bool) -> ReportResourcePolicy:
    """根据配置构建报告 PDF 导出资源访问策略。"""
    font_roots = tuple(
        dict.fromkeys(
            Path(font_path).resolve().parent
            for font_path in (settings.PDF_CJK_FONT_PATH, settings.PDF_CJK_BOLD_FONT_PATH)
            if font_path
        )
    )
    if allow_remote_images:
        default_upload_host = _resolve_default_upload_host()
        internal_allowed_hosts = _normalize_allowed_hosts() | (
            {default_upload_host} if default_upload_host else frozenset()
        )
    else:
        internal_allowed_hosts = frozenset()
    allow_remote = bool(allow_remote_images and getattr(settings, "REPORT_EXPORT_REMOTE_IMAGE_ALLOW_REMOTE", True))
    return ReportResourcePolicy(
        allow_remote=allow_remote,
        allow_private_networks=False,
        allowed_hosts=None,
        base_dir=None,
        extra_roots=font_roots,
        allow_local_outside_base=False,
        max_resource_bytes=settings.REPORT_EXPORT_REMOTE_IMAGE_MAX_BYTES,
        max_image_pixels=settings.REPORT_EXPORT_REMOTE_IMAGE_MAX_IMAGE_PIXELS,
        max_resources=settings.REPORT_EXPORT_REMOTE_IMAGE_MAX_RESOURCES,
        max_total_bytes=settings.REPORT_EXPORT_REMOTE_IMAGE_MAX_TOTAL_BYTES,
        max_fetch_seconds=settings.REPORT_EXPORT_REMOTE_IMAGE_MAX_FETCH_SECONDS,
        allow_remote_pdf_backgrounds=False,
        internal_allowed_hosts=internal_allowed_hosts,
        internal_allowed_networks=_parse_allowed_networks(),
    )
