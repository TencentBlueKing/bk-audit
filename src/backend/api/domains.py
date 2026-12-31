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

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

from api.constants import AIAgentCode, APIProvider
from api.utils import get_agent_base_url, get_endpoint, normalize_iam_v4_gateway_url
from core.tenant import use_multi_tenant_mode

APIGW_ENABLED = settings.USE_APIGW
_TENANT_ENABLED = use_multi_tenant_mode()

# 权限中心地址
BK_IAM_API_URL = (
    get_endpoint(settings.BK_IAM_APIGW_NAME, stag="prod")
    if _TENANT_ENABLED
    else get_endpoint(settings.BK_IAM_APIGW_NAME, stag="stage")
)

# 日志平台
BK_LOG_API_URL = (
    (settings.BK_LOG_API_URL or get_endpoint(settings.LOG_APIGW_NAME))
    if APIGW_ENABLED
    else get_endpoint(settings.BK_LOG_ESB_NAME, APIProvider.ESB)
)

# PaaSV3
BK_PAAS_API_URL = get_endpoint(settings.BK_PAAS_APIGW_NAME, stage="prod")

# User Manage
USER_MANAGE_URL = get_endpoint(settings.USERMANAGE_ESB_NAME, APIProvider.ESB)

# BkBase
BK_BASE_API_URL = settings.BK_BASE_API_URL or get_endpoint(settings.BK_BASE_APIGW_NAME, stag="test")
BK_BASE_DEBUG_API_URL = settings.BK_BASE_DEBUG_API_URL or BK_BASE_API_URL

# BkMonitor
BK_MONITOR_API_URL = (
    get_endpoint(settings.BK_MONITOR_APIGW_NAME, stag="stage")
    if APIGW_ENABLED
    else get_endpoint(settings.MONITOR_V3_ESB_NAME, provider=APIProvider.ESB)
)
BK_MONITOR_METRIC_PROXY_URL = settings.BK_MONITOR_METRIC_PROXY_URL

# CMSI
BK_CMSI_API_URL = settings.BK_CMSI_API_URL or get_endpoint(settings.CMSI_ESB_NAME, APIProvider.ESB, stage="prod")

# TOF 外部邮箱：默认按 TOF 接口路径拼接，支持 BKAPP_TOF_API_URL 完整地址覆盖。
BK_COMPONENT_BASE_URL = (getattr(settings, "BK_COMPONENT_API_URL", "") or "").rstrip("/")
BK_TOF_API_URL = settings.BK_TOF_API_URL or (
    f"{BK_COMPONENT_BASE_URL}/component/compapi/tof" if BK_COMPONENT_BASE_URL else ""
)

# Watermark
WATERMARK_API_URL = get_endpoint(settings.DEVSECOPS_APIGW_NAME, APIProvider.APIGW)

# BK SOps
BK_SOPS_API_URL = settings.BK_SOPS_API_URL or get_endpoint(settings.BK_SOPS_APIGW_NAME, APIProvider.APIGW, stag="stage")

# BK SEC 网关地址
BKSEC_API_URL = settings.BKSEC_API_URL or get_endpoint(settings.BKSEC_APIGW_NAME, APIProvider.APIGW)

# BK SEC 发单插件 Config 同步地址
BKSEC_PLUGIN_CONFIG_API_URL = settings.BKSEC_PLUGIN_CONFIG_API_URL

# BK ITSM
BK_ITSM_API_URL = (
    get_endpoint(settings.BK_ITSM_APIGW_NAME, APIProvider.APIGW)
    if APIGW_ENABLED
    else get_endpoint(settings.ITSM_ESB_NAME, APIProvider.ESB)
)

# BK ITSM V4
BK_ITSM_V4_API_URL = get_endpoint(settings.BK_ITSM_V4_APIGW_NAME, APIProvider.APIGW)

# BK Vision
BK_VISION_API_URL = settings.BK_VISION_API_URL
if not BK_VISION_API_URL:
    BK_VISION_API_URL = get_endpoint(settings.BK_VISION_API_NAME, APIProvider.APIGW, stag="stag-new")


def get_iam_v4_gateway_url() -> str:
    """业务请求和模型同步共用网关选择规则，模型同步在 V3 模式下也可执行。"""
    return settings.BK_IAM_V4_API_URL or get_endpoint(
        settings.BKIAM_APIGW_NAME, APIProvider.APIGW, stag="stage", stage="prod" if use_multi_tenant_mode() else None
    )


BK_IAM_V4_API_URL = get_iam_v4_gateway_url()
if settings.IAM_PERMISSION_BACKEND == "v4":
    # 启用 V4 时只校验一次最终网关，调用方直接使用；不在错误里带出配置值。
    try:
        BK_IAM_V4_API_URL = normalize_iam_v4_gateway_url(BK_IAM_V4_API_URL)
    except ValueError:
        raise ImproperlyConfigured(
            "Invalid BKAPP_BK_IAM_V4_API_URL: expected an HTTPS gateway URL with a stage path "
            "and no credentials, query, or fragment."
        ) from None

# AI 智能体（审计报告 — 保留 domains 入口供 bk_plugins_ai_audit_report 使用）
AI_AUDIT_REPORT_API_URL = get_agent_base_url(AIAgentCode.AUDIT_REPORT)

# AI Audit Analyse (分析智能体)
AI_AUDIT_ANALYSE_API_URL = settings.AI_AUDIT_ANALYSE_API_URL or get_endpoint(
    settings.AI_AUDIT_ANALYSE_APIGW_NAME, APIProvider.APIGW, stage="prod"
)
