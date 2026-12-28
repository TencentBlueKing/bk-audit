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
from django.conf import settings
from django.utils.translation import gettext_lazy

from api.constants import APIProvider
from api.utils import get_endpoint


class CMSIResource(BkApiResource, abc.ABC):
    module_name = "bk_cmsi"
    platform_authorization = True
    use_external_channel = False
    IS_STANDARD_FORMAT = False

    @property
    def base_url(self):
        """内部邮件、短信等渠道走原环境 ESB；企业微信 RTX 和企微群使用 BKAPP_CMSI_URL。"""
        if self.use_external_channel and settings.BK_CMSI_API_URL:
            return settings.BK_CMSI_API_URL
        return get_endpoint(settings.CMSI_ESB_NAME, APIProvider.ESB, stage="prod")

    def add_esb_info_before_request(self, params: dict) -> dict:
        """新渠道在完整配置外部环境身份时复用该身份，否则沿用平台身份。"""
        params = super().add_esb_info_before_request(params)
        if not self.use_external_channel:
            return params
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
        if not data.get("result", True) and data.get("code") != 0:
            msg = data.get("message", "")
            logger.error(
                "【Module: %s】【Action: %s】get error：%s",
                self.module_name,
                self.action,
                msg,
                extra=dict(module_name=self.module_name, url=response.request.url),
            )
            raise APIRequestError(
                module_name=self.module_name,
                url=self.action,
                result=data,
            )
        return data


class GetMsgType(CMSIResource):
    name = gettext_lazy("获取消息类型")
    method = "GET"
    action = "/get_msg_type/"


class SendMail(CMSIResource):
    name = gettext_lazy("发送邮件")
    method = "POST"
    action = "/send_mail/"


class SendRtx(CMSIResource):
    name = gettext_lazy("发送企业微信")
    method = "POST"
    action = "/send_rtx/"
    use_external_channel = True

    def build_request_data(self, validated_request_data):
        data = super().build_request_data(validated_request_data)
        title = data.get("title")
        if not isinstance(title, str) or not title.strip():
            title, content = self._extract_fallback_title(data.get("content"))
            data["title"] = title
            data["content"] = content
        return data

    @staticmethod
    def _extract_fallback_title(content):
        raw_content = str(content or "")
        lines = raw_content.splitlines()
        for index, raw_line in enumerate(lines):
            line = raw_line.strip().strip("*").strip()
            if not line:
                continue
            remaining = "\n".join(lines[index + 1 :]).strip()
            return line[:200], remaining or raw_content
        return "蓝鲸审计中心", raw_content


class SendVoice(CMSIResource):
    name = gettext_lazy("发送语音")
    method = "POST"
    action = "/send_voice_msg/"


class SendMsg(CMSIResource):
    name = gettext_lazy("发送消息")
    method = "POST"
    action = "/send_msg/"


class SendWeixin(CMSIResource):
    name = gettext_lazy("发送微信")
    method = "POST"
    action = "/send_weixin/"


class NewWecomSender(CMSIResource):
    name = gettext_lazy("创建企业微信群机器人发送者")
    method = "POST"
    action = "/new_wecom_sender/"
    use_external_channel = True


class SendWecomRobot(CMSIResource):
    name = gettext_lazy("发送企业微信群机器人消息")
    method = "POST"
    action = "/send_wecom_robot/"
    use_external_channel = True
