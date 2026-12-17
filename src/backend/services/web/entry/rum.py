# -*- coding: utf-8 -*-
"""
TencentBlueKing is pleased to support the open source community by making
蓝鲸智云 - 审计中心 (BlueKing - Audit Center) available.
Copyright (C) 2023 THL A29 Limited,
a Tencent company. All rights reserved.
Licensed under the MIT License (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at http://opensource.org/licenses/MIT
Unless required by applicable law or agreed to in writing,
software distributed under the License is distributed on
an "AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND,
either express or implied. See the License for the
specific language governing permissions and limitations under the License.
We undertake not to change the open source license (MIT license) applicable
to the current version of the project delivered to anyone in the future.
"""

import math
from typing import List, Optional, Tuple
from urllib.parse import urlsplit, urlunsplit

from django.conf import settings

_RUM_PATH_SUFFIX = "/v1/rum"


def normalize_collector_endpoint(raw: str) -> Optional[str]:
    """返回 Collector 根地址。空串表示未配置，None 表示已填写但非法。"""
    value = str(raw or "").strip()
    if not value:
        return ""
    try:
        parts = urlsplit(value)
    except ValueError:
        return None
    if parts.scheme not in {"http", "https"} or not parts.hostname:
        return None
    if parts.username or parts.password or parts.query or parts.fragment:
        return None
    path = parts.path.rstrip("/")
    if path.endswith(_RUM_PATH_SUFFIX):
        path = path[: -len(_RUM_PATH_SUFFIX)].rstrip("/")
    if path:
        return None
    return urlunsplit((parts.scheme, parts.netloc, "", "", ""))


def parse_sample_rate(raw: str) -> Tuple[Optional[float], bool]:
    """解析可选采样率。未配置返回 (None, True)；0 是合法值。"""
    value = str(raw or "").strip()
    if not value:
        return None, True
    try:
        rate = float(value)
    except (TypeError, ValueError):
        return None, False
    if math.isnan(rate) or math.isinf(rate) or rate < 0 or rate > 1:
        return None, False
    return rate, True


def build_rum_meta_config(*, version: str) -> Tuple[dict, List[str]]:
    """从部署环境组装可入库的 RUM 配置。返回值不含 token。"""
    enabled_flag = bool(settings.BKAPP_RUM_ENABLED)
    name = str(settings.BKAPP_RUM_APPLICATION_NAME or "").strip()
    environment = str(settings.BKAPP_RUM_ENVIRONMENT or "").strip()
    endpoint = normalize_collector_endpoint(settings.BKAPP_RUM_ENDPOINT)
    rate, rate_ok = parse_sample_rate(settings.BKAPP_RUM_SAMPLE_RATE)
    notes = []
    if endpoint is None:
        notes.append("invalid_endpoint")
        endpoint = ""
    if not rate_ok:
        notes.append("invalid_sample_rate")
    if enabled_flag and not name:
        notes.append("missing_application_name")
    if enabled_flag and not environment:
        notes.append("missing_environment")
    if enabled_flag and not endpoint and "invalid_endpoint" not in notes:
        notes.append("missing_endpoint")

    config = {
        "enabled": enabled_flag and bool(name) and bool(environment) and bool(endpoint) and rate_ok,
        "application": {
            "name": name,
            "environment": environment,
            "version": version or "",
        },
        "transport": {"endpoint": endpoint},
    }
    if rate_ok and rate is not None:
        config["session"] = {"sampleRate": rate}
    return config, notes


def _sample_rate_from_stored(stored: dict) -> Optional[float]:
    session = stored.get("session")
    if not isinstance(session, dict) or "sampleRate" not in session:
        return None
    rate = session.get("sampleRate")
    if isinstance(rate, bool) or not isinstance(rate, (int, float)):
        return None
    if math.isnan(rate) or math.isinf(rate) or rate < 0 or rate > 1:
        return None
    return float(rate)


def build_homepage_rum(stored, *, token: str, version: str) -> dict:
    """组装首页 rum。未就绪时只返回 enabled=false，并忽略库里可能误写的 token。"""
    if not isinstance(stored, dict) or not stored.get("enabled"):
        return {"enabled": False}

    application = stored.get("application") if isinstance(stored.get("application"), dict) else {}
    transport = stored.get("transport") if isinstance(stored.get("transport"), dict) else {}
    name = str(application.get("name") or "").strip()
    environment = str(application.get("environment") or "").strip()
    endpoint = normalize_collector_endpoint(transport.get("endpoint"))
    browser_token = str(token or "").strip()
    if not name or not environment or not endpoint or not browser_token:
        return {"enabled": False}

    rum = {
        "enabled": True,
        "application": {
            "name": name,
            "environment": environment,
            "version": version or str(application.get("version") or ""),
        },
        "transport": {"endpoint": endpoint, "token": browser_token},
    }
    sample_rate = _sample_rate_from_stored(stored)
    if sample_rate is not None:
        rum["session"] = {"sampleRate": sample_rate}
    return rum
