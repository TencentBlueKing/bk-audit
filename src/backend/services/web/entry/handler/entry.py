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

import os

from bk_resource import resource
from blueapps.account.conf import ConfFixture  # noqa
from blueapps.utils.logger import logger
from django.conf import settings

from apps.bk_crypto.crypto import asymmetric_cipher
from apps.feature.constants import FeatureTypeChoices
from apps.feature.handlers import FeatureHandler, get_entry_feature_toggle
from apps.meta.models import GlobalMetaConfig
from apps.permission.handlers.actions import ActionEnum
from core.tenant import use_multi_tenant_mode
from services.web.bkbase.common import get_bkbase_version
from services.web.bkbase.constants import BKBaseVersion
from services.web.entry.constants import (
    AGENT_AUTH_KEY,
    AI_PRACTICES_KEY,
    AUDIT_DOC_CONFIG_KEY,
    BKBASE_WEB_URL_KEY,
    BKVISION_WEB_URL_KEY,
    DEFAULT_AI_PRACTICES,
    DEFAULT_QUERY_STRING_HELP_ENV_KEY,
    DEFAULT_QUERY_STRING_HELP_KEY,
    DEFAULT_SCHEMA_HELP,
    DEFAULT_SCHEMA_HELP_KEY,
    IAM_WEB_URL_KEY,
    IEG_STD_OP_DOC_URL_KEY,
    PERMISSION_MODEL_IWIKI_URL_KEY,
    PLATFORM_ADMIN_USERS_KEY,
    RUM_CONFIG_KEY,
    SDK_CONFIG_KEY,
    SEARCH_RULE_IWIKI_URL_KEY,
    V3_SYSTEM_CREATE_URL_KEY,
    VISION_SHARE_PERMISSION_URL_KEY,
)
from services.web.entry.rum import build_homepage_rum
from services.web.entry.serializers import AgentAuthConfigSerializer


class EntryHandler(object):
    """
    EntryHandler
    """

    @classmethod
    def entry(cls, request) -> dict:
        static_url = settings.STATIC_URL.replace("http://", "//")
        app_subdomains = os.getenv("BKAPP_ENGINE_APP_DEFAULT_SUBDOMAINS", None)
        if app_subdomains:
            static_url = "//%s/static/" % app_subdomains.split(";")[0]

        # 每次加载首屏都按当前 AI 开关决定入口显隐，避免单租户后台调整后仍显示旧状态。
        feature_toggle = {
            **get_entry_feature_toggle(),
            "bkbase_project_rt_lazy_load": get_bkbase_version() == BKBaseVersion.V4,
        }

        show_diagnosis = feature_toggle.get(FeatureTypeChoices.SYSTEM_DIAGNOSIS.value, True)

        # 首屏用存储列表权限控制存储管理入口。
        storage_action = ActionEnum.LIST_STORAGE.id
        results = resource.permission.check_permission(action_ids=storage_action)
        super_manager = results.get(storage_action, False)

        data = {
            # 应用信息
            "app_code": settings.APP_CODE,
            "site_url": settings.SITE_URL,
            # 用户信息
            "username": request.user.username,
            "super_manager": super_manager,
            "platform_admin_users": GlobalMetaConfig.get(PLATFORM_ADMIN_USERS_KEY, default=[]),
            # 远程静态资源url
            "remote_static_url": settings.REMOTE_STATIC_URL,
            # 静态资源
            "static_url": static_url,
            "static_version": settings.STATIC_VERSION,
            # 登录跳转链接
            "login_url": ConfFixture.LOGIN_URL,
            # 特性开关
            "feature_toggle": feature_toggle,
            # TAM
            "aegis_id": settings.AEGIS_ID,
            # 申请场景权限企业微信uin
            "iegsec_helper": settings.BKAPP_IEGSEC_HELPER,
            # 页面信息
            "help_info": {
                "query_string": cls.get_query_help(),
                "schema": cls.get_schema_help(),
                "ai_practices": GlobalMetaConfig.get(AI_PRACTICES_KEY, default=DEFAULT_AI_PRACTICES),
            },
            # 语言
            "language": {
                "available": [{"id": lang_code, "name": desc} for lang_code, desc in settings.LANGUAGES],
                "name": settings.LANGUAGE_COOKIE_NAME,
                "domain": settings.LANGUAGE_COOKIE_DOMAIN,
            },
            # 业务
            "bk_biz_id": settings.DEFAULT_BK_BIZ_ID,
            # 加密算法
            "public_key": asymmetric_cipher.export_public_key(),
            "encryption_algorithm": settings.BKCRYPTO["ASYMMETRIC_CIPHER_TYPE"],
            # 全局配置
            "shared_res_url": settings.BK_SHARED_RES_URL,
            "version": cls.get_version(),
            # 系统诊断
            "system_diagnosis": {
                "iam_web_url": GlobalMetaConfig.get(IAM_WEB_URL_KEY, default=""),
                "ieg_std_op_doc_url": GlobalMetaConfig.get(IEG_STD_OP_DOC_URL_KEY, default="")
                if show_diagnosis
                else "",
            },
            # 工具
            "tool": {"vision_share_permission_url": GlobalMetaConfig.get(VISION_SHARE_PERMISSION_URL_KEY, default="")},
            # 三方系统地址
            "third_party_system": {
                "bkbase_web_url": GlobalMetaConfig.get(BKBASE_WEB_URL_KEY, default=""),
                "v3_system_create_url": GlobalMetaConfig.get(V3_SYSTEM_CREATE_URL_KEY, default=""),
                "bkvision_web_url": GlobalMetaConfig.get(BKVISION_WEB_URL_KEY, default=""),
            },
            # 三方文档地址
            "third_doc_url": {
                "search_rule_iwiki_url": GlobalMetaConfig.get(SEARCH_RULE_IWIKI_URL_KEY, default=""),
                "permission_model_iwiki_url": GlobalMetaConfig.get(PERMISSION_MODEL_IWIKI_URL_KEY, default=""),
                "scene_iwiki_url": settings.BKAPP_SCENE_IWIKI_URL,
            },
            "tenant_config": {
                'BKPAAS_MULTI_TENANT_MODE': use_multi_tenant_mode(),
                'BK_TENANT_ID': settings.BK_TENANT_ID,
                'BK_USER_WEB_APIGW_URL': cls.get_user_web_apigw_url(),
            },
            # metric
            "metric": {"metric_report_trace_url": settings.METRIC_REPORT_TRACE_URL},
            "sdk_config": GlobalMetaConfig.get(SDK_CONFIG_KEY, default={}),
            "audit_doc_config": GlobalMetaConfig.get(AUDIT_DOC_CONFIG_KEY, default={}),
            "agent_auth": cls.get_agent_auth_config(),
            "rum": cls.get_rum_config(),
        }
        return data

    @classmethod
    def get_rum_config(cls) -> dict:
        """首页 RUM 配置。关闭、未初始化或缺少必填项、token 时只返回 enabled=false。"""
        stored = GlobalMetaConfig.get(RUM_CONFIG_KEY, default=None)
        return build_homepage_rum(stored, token=getattr(settings, "BKAPP_RUM_TOKEN", ""), version=cls.get_version())

    @classmethod
    def get_agent_auth_config(cls):
        serializer = AgentAuthConfigSerializer(data=GlobalMetaConfig.get(AGENT_AUTH_KEY, default={}))
        if not serializer.is_valid():
            logger.warning("invalid agent_auth global meta config")
            return {"agents": []}
        return serializer.validated_data

    @classmethod
    def get_version(cls):
        file = os.path.join(settings.BASE_DIR, "VERSION")
        try:
            with open(file, "r") as file:
                return file.read().strip() or str()
        except Exception as err:  # NOCC:broad-except(需要处理所有异常)
            logger.exception(f"GetVersion Failed => {err}")
            return str()

    @classmethod
    def get_user_web_apigw_url(cls):
        """
        获取人员选择器 API 的网关地址
        返回格式: BK_API_URL_TMPL + 网关环境
        """
        stage = os.getenv('BKPAAS_ENVIRONMENT', 'stag')
        base_url = settings.BK_API_URL_TMPL.format(api_name='bk-user-web').rstrip('/')
        # 如果是 http 则转换为 https
        if base_url.startswith('http://'):
            base_url = base_url.replace('http://', 'https://', 1)
        return f"{base_url}/{stage}"

    @classmethod
    def get_query_help(cls):
        return GlobalMetaConfig.get(
            DEFAULT_QUERY_STRING_HELP_KEY,
            default=os.getenv(
                DEFAULT_QUERY_STRING_HELP_ENV_KEY,
                (
                    "https://bk.tencent.com/docs/markdown/ZH/LogSearch/4.6"
                    "/UserGuide/ProductFeatures/data-visualization/query_string.md"
                ),
            ),
        )

    @classmethod
    def get_schema_help(cls):
        return GlobalMetaConfig.get(DEFAULT_SCHEMA_HELP_KEY, default=DEFAULT_SCHEMA_HELP)


class WatermarkFeature:
    @property
    def available(self) -> bool:
        if FeatureHandler(FeatureTypeChoices.WATERMARK).check():
            return True
        return False
