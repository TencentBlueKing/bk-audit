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

from django.utils.translation import gettext_lazy
from rest_framework import status
from rest_framework.renderers import JSONRenderer
from rest_framework.settings import api_settings
from rest_framework.status import is_success

# 第三方接口异常时按 status_code 分桶，外层 message 走固定文案，原文留在 data.data。
_TOOL_EXECUTE_FORBIDDEN_MESSAGE = gettext_lazy("无数据权限，请联系场景管理员")
_TOOL_EXECUTE_BAD_REQUEST_MESSAGE = gettext_lazy("参数异常，联系场景管理员")
_TOOL_EXECUTE_SERVER_ERROR_MESSAGE = gettext_lazy("请求异常，联系场景管理员")
_TOOL_EXECUTE_GENERIC_MESSAGE = gettext_lazy("调用接口错误，请联系场景管理员")


class APIRenderer(JSONRenderer):
    """
    统一的结构封装返回内容
    """

    SUCCESS_CODE = 0
    IAM_PERMISSION_CODE = "9900403"

    def render(self, data, accepted_media_type=None, renderer_context=None):
        """
        统一处理返回数据
        """
        from blueapps.utils.request_provider import get_or_create_local_request_id

        response = renderer_context["response"]
        req_id = get_or_create_local_request_id()

        res_data = {
            "result": True,
            "code": self.SUCCESS_CODE,
            "data": None,
            "message": None,
            "request_id": req_id,
            "trace_id": getattr(renderer_context.get("request", object()), "otel_trace_id", None),
        }

        if is_success(response.status_code):
            response.status_code = status.HTTP_200_OK
            res_data["data"] = data
            res_data["code"] = self.SUCCESS_CODE
            message = self._extract_tool_execute_message(data)
            if message:
                res_data["message"] = message
            return super(APIRenderer, self).render(res_data, accepted_media_type, renderer_context)

        code = response.status_code
        message = response.data
        data = response.data
        errors = response.data
        if isinstance(response.data, dict) and "code" in response.data:
            code = response.data["code"]
            message = self.format_error_message(response.data["message"])
            errors = response.data["data"]
        else:
            message = self.format_error_message(message)

        # 错误输出
        res_data.update({"result": False, "code": code, "message": message})
        if str(code) == self.IAM_PERMISSION_CODE:
            res_data["data"] = errors
        else:
            res_data["errors"] = errors

        return super(APIRenderer, self).render(res_data, accepted_media_type, renderer_context)

    @staticmethod
    def _extract_tool_execute_message(data):
        """第三方失败时按 status_code 返回固定文案，原文留在 data.data；HTTP 200 不改写。"""
        if not isinstance(data, dict) or "tool_type" not in data:
            return None
        inner = data.get("data")
        if not isinstance(inner, dict):
            return None
        status_code = inner.get("status_code")
        if not isinstance(status_code, int):
            return None
        if status_code == 200:
            return None
        if status_code == 403:
            return _TOOL_EXECUTE_FORBIDDEN_MESSAGE
        if status_code == 400:
            return _TOOL_EXECUTE_BAD_REQUEST_MESSAGE
        if status_code == 500:
            return _TOOL_EXECUTE_SERVER_ERROR_MESSAGE
        if status_code >= 400:
            return _TOOL_EXECUTE_GENERIC_MESSAGE
        return None

    def format_error_message(self, error):  # pylint: disable=no-self-use
        """
        将 DRF 校验错误统一转为前端可直接展示的字符串。
        """
        if isinstance(error, dict):
            if set(error.keys()) == {api_settings.NON_FIELD_ERRORS_KEY}:
                return self.format_error_message(error[api_settings.NON_FIELD_ERRORS_KEY])
            return self.pretty_dict(error)
        if isinstance(error, (list, tuple)):
            return "; ".join(self.format_error_message(item) for item in error)
        if error is None:
            return error
        return str(error)

    def pretty_dict(self, dict_data):
        """
        将字典转为字符串返回
        格式: {key}: {value}
        """
        if not isinstance(dict_data, dict) or not dict_data:
            return dict_data
        res = []
        for key, value in dict_data.items():
            res.append(f"{key}: {self.format_error_message(value)}")
        return "; ".join(res)


class API200Renderer(APIRenderer):
    SUCCESS_CODE = 200
