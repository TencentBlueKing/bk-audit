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
from bk_resource.exceptions import APIRequestError
from bk_resource.utils.logger import logger
from django.conf import settings
from django.utils.translation import gettext_lazy

from api.constants import APIProvider
from api.utils import get_endpoint
from core.bk_api_base import AuditBkApiResource


class CMSIResource(AuditBkApiResource, abc.ABC):
    module_name = "bk_cmsi"
    application_only = True
    platform_authorization = True
    use_external_channel = False
    IS_STANDARD_FORMAT = False

    @property
    def base_url(self):
        """多租户走 APIGW；单租户内部邮件/短信等走原环境 ESB，RTX/企微群使用 BKAPP_CMSI_URL。"""
        if self.use_multi_tenant_mode():
            return get_endpoint(settings.BK_CMSI_APIGW_NAME, APIProvider.APIGW, stage="prod")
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
        # V1 部分成功仍返回 200，保留原始结果供通知记录；失败时 SDK 会丢失嵌套错误。
        if self.use_multi_tenant_mode() and not response.ok:
            try:
                payload = response.json()
            except ValueError:
                payload = None
            error = payload.get("error") if isinstance(payload, dict) else None
            if isinstance(error, dict):
                failed = (error.get("data") or {}).get("failed", [])
                raise APIRequestError(
                    module_name=self.module_name,
                    url=self.action,
                    status_code=response.status_code,
                    result={
                        "code": error.get("code"),
                        "message": f"[{error.get('code')}] {error.get('message')}; failed={failed}",
                        "failed": failed,
                    },
                )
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

    @property
    def action(self):
        if self.use_multi_tenant_mode():
            return "/v1/channels/"
        return "/get_msg_type/"


class SendMail(CMSIResource):
    name = gettext_lazy("发送邮件")
    method = "POST"

    @property
    def action(self):
        if self.use_multi_tenant_mode():
            return "/v1/send_mail/"
        return "/send_mail/"


class SendRtx(CMSIResource):
    name = gettext_lazy("发送企业微信")
    method = "POST"
    use_external_channel = True

    @property
    def action(self):
        if self.use_multi_tenant_mode():
            return "/v1/send_rtx/"
        return "/send_rtx/"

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

    @property
    def action(self):
        if self.use_multi_tenant_mode():
            return "/v1/send_voice/"
        return "/send_voice_msg/"


class SendMsg(CMSIResource):
    name = gettext_lazy("发送消息")
    method = "POST"

    @property
    def action(self):
        if self.use_multi_tenant_mode():
            return "/v1/send_sms/"
        return "/send_msg/"

    def build_request_data(self, validated_request_data):
        data = super().build_request_data(validated_request_data)
        if self.use_multi_tenant_mode():
            data.pop("msg_type", None)
            data.pop("title", None)
        return data


class SendWeixin(CMSIResource):
    name = gettext_lazy("发送微信")
    method = "POST"

    @property
    def action(self):
        if self.use_multi_tenant_mode():
            return "/v1/send_weixin/"
        return "/send_weixin/"

    def build_request_data(self, validated_request_data):
        data = super().build_request_data(validated_request_data)
        if self.use_multi_tenant_mode() and "data" in data:
            message = dict(data.pop("data"))
            for key in ("wx_qy_agentid", "wx_qy_corpsecret", "url"):
                if key in message:
                    data[key] = message.pop(key)
            data["message_data"] = message
        return data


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
