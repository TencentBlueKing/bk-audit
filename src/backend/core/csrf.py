"""Helpers for narrowly trusting local development origins."""

import ipaddress
import re

_DNS_LABEL = re.compile(r"^[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?$")
_VALID_PORT = r"(?:[1-9][0-9]{0,3}|[1-5][0-9]{4}|6[0-4][0-9]{3}|65[0-4][0-9]{2}|655[0-2][0-9]|6553[0-5])"


def parse_trusted_dev_hosts(value):
    """Parse a comma-separated list of exact DNS names, rejecting patterns/IPs."""
    hosts = []
    for item in value.split(","):
        host = item.strip().lower()
        if not host:
            continue
        labels = host.split(".")
        if len(host) > 253 or any(not _DNS_LABEL.fullmatch(label) for label in labels) or _is_ip_address(host):
            raise ValueError(f"Invalid trusted development host: {item.strip()}")
        if host not in hosts:
            hosts.append(host)
    return tuple(hosts)


def trusted_dev_origin_regexes(hosts):
    """Build HTTPS origin regexes that permit any syntactically valid port."""
    return tuple(rf"\Ahttps://{re.escape(host)}(?::{_VALID_PORT})?\Z" for host in hosts)


def is_trusted_dev_origin(origin, regexes):
    """Match a browser Origin against the shared HTTPS development patterns."""
    return any(re.fullmatch(pattern, origin) for pattern in regexes)


def _is_ip_address(host):
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True
