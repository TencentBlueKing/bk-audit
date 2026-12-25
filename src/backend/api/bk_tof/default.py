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

import abc
import os

import requests
from bk_resource import BkApiResource
from bk_resource.exceptions import APIRequestError
from bk_resource.utils.logger import logger
from django.utils.translation import gettext_lazy

from api.domains import BK_TOF_API_URL


class TOFResource(BkApiResource, abc.ABC):
    base_url = BK_TOF_API_URL
    module_name = "bk_tof"
    platform_authorization = True
    IS_STANDARD_FORMAT = False

    def add_esb_info_before_request(self, params: dict) -> dict:
        """配置 BKSEC 插件应用凭证时复用该身份访问外部环境，同时保留平台用户身份参数。"""
        params = super().add_esb_info_before_request(params)
        app_code = os.getenv("BKAPP_BKSEC_PLUGIN_APP_CODE")
        app_secret = os.getenv("BKAPP_BKSEC_PLUGIN_APP_SECRET")
        cloud_access_token = os.getenv("BKAPP_CLOUD_ACCESS_TOKEN")
        if app_code and app_secret and cloud_access_token:
            params["bk_app_code"] = app_code
            params["bk_app_secret"] = app_secret
            params["access_token"] = cloud_access_token
            params.pop("bk_username", None)
            cloud_username = os.getenv("BKAPP_CLOUD_ACCESS_USERNAME")
            if cloud_username:
                params["bk_username"] = cloud_username
        return params

    def parse_response(self, response: requests.Response) -> any:
        data = super().parse_response(response)
        code = str(data.get("code", ""))
        if not data.get("result") or code not in ("0", "00"):
            logger.error(
                "【Module: %s】【Action: %s】get error：code=%s message=%s",
                self.module_name,
                self.action,
                code,
                data.get("message", ""),
                extra=dict(module_name=self.module_name, url=response.request.url),
            )
            raise APIRequestError(module_name=self.module_name, url=self.action, result=data)
        return data


class SendMail(TOFResource):
    name = gettext_lazy("TOF 发送外部邮箱")
    method = "POST"
    action = "/send_mail/"
