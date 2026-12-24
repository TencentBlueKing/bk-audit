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
import json
import math

from bk_resource.exceptions import APIRequestError
from blueapps.utils.logger import logger
from django.conf import settings
from django.utils.translation import gettext_lazy
from requests.exceptions import HTTPError

from api.bk_iam_v4.constants import FETCH_ALL_SYSTEMS_MAX_PAGE_SIZE
from api.bk_iam_v4.serializers import (
    AddAuthorizationRequestSerializer,
    BatchCreateRoleRequestSerializer,
    DeleteRoleRequestSerializer,
    DirectAuthByResourcesRequestSerializer,
    DirectAuthRequestSerializer,
    GeneratePermApplyUrlRequestSerializer,
    ListAuthorizationSubjectRequestSerializer,
    ListAuthorizedResourceRequestSerializer,
    ListSystemRequestSerializer,
    RetrieveSystemRequestSerializer,
    RevokeAuthorizationRequestSerializer,
)
from api.domains import BK_IAM_V4_API_URL
from core.bk_api_base import AuditBkApiResource
from core.tenant import TENANT_ID_HEADER, get_platform_operator


class IAMV4BaseResource(AuditBkApiResource, abc.ABC):
    module_name = "bk_iam_v4"
    # 多租户只向网关发送应用凭据，鉴权主体和业务操作人由 subject、X-Bkiam-Operator 指定。
    application_only = True

    @property
    def base_url(self):
        return BK_IAM_V4_API_URL

    def parse_response(self, response):
        try:
            result_json = response.json()
        except Exception:
            result_json = None

        try:
            response.raise_for_status()
        except HTTPError as err:
            if isinstance(result_json, dict):
                error = result_json.get("error")
                if not isinstance(error, dict):
                    error = {}
                code = error.get("code") or result_json.get("code")
                message = error.get("message") or result_json.get("message")
                if code or message:
                    raise APIRequestError(
                        module_name=self.module_name,
                        url=self.action,
                        status_code=response.status_code,
                        result={
                            "code": code,
                            "message": message,
                            "request_id": result_json.get("request_id"),
                        },
                    ) from err
            raise

        return super().parse_response(response)

    def build_url(self, validated_request_data):
        url = super().build_url(validated_request_data)
        for key in self.url_keys:
            validated_request_data.pop(key, None)
        return url


class IAMV4OperatorResource(IAMV4BaseResource, abc.ABC):
    """带 X-Bkiam-Operator 的角色管理接口（授权/撤销/成员查询）。

    审批回调、Celery 轮询与成员同步等后台链路调用这些接口时没有 Web request，
    业务操作人优先使用显式 operator，
    未传时多租户使用租户管理员，单租户使用原平台账号。
    """

    operator_field = "operator"

    def build_header(self, validated_request_data: dict) -> dict:
        headers = super().build_header(validated_request_data)
        headers["X-Bkiam-Operator"] = validated_request_data.get(self.operator_field) or get_platform_operator()
        return headers

    def before_request(self, kwargs: dict) -> dict:
        kwargs = super().before_request(kwargs)
        body = kwargs.get("json")
        if isinstance(body, dict):
            body.pop(self.operator_field, None)
        return kwargs


class IAMV4AuthorizationResource(IAMV4OperatorResource, abc.ABC):
    def before_request(self, kwargs: dict) -> dict:
        kwargs = super().before_request(kwargs)
        body = kwargs.get("json")
        if isinstance(body, dict):
            kwargs["json"] = body["authorizations"]
        return kwargs


class ListSystemResource(IAMV4BaseResource):
    name = gettext_lazy("获取IAM系统列表")
    action = "/api/v1/open/rbac/share/model/systems/"
    method = "GET"
    RequestSerializer = ListSystemRequestSerializer

    def fetch_all(self, *args, **kwargs):
        data = self.request({"page": 1, "page_size": 1})
        total = data["count"]
        resp_data = []
        for i in range(0, math.ceil(total / FETCH_ALL_SYSTEMS_MAX_PAGE_SIZE)):
            params = {"page": i + 1, "page_size": FETCH_ALL_SYSTEMS_MAX_PAGE_SIZE}
            data = self.request(params)
            resp_data.extend(data["results"])
        return resp_data


class RetrieveSystemResource(IAMV4BaseResource):
    name = gettext_lazy("获取IAM系统详情")
    method = "GET"
    url_keys = ["system_id"]
    RequestSerializer = RetrieveSystemRequestSerializer

    @property
    def action(self):
        return settings.BK_IAM_V4_SYSTEM_DETAIL_ACTION


class RetrieveCallbackSystemResource(RetrieveSystemResource):
    """复用系统详情接口，仅以应用身份读取回调认证 token。"""

    TIMEOUT = (5, 10)
    # 系统详情包含回调凭据，仅记录下方脱敏后的错误元数据。
    support_data_collect = False

    def parse_response(self, response):
        try:
            return super().parse_response(response)
        except APIRequestError as error:
            # 回调对外只返回 503，内部保留网关错误信息，不输出包含凭据的响应体。
            logger.error(
                "IAM V4 callback credential lookup failed: status=%s code=%s request_id=%s",
                error.status_code,
                error.data.get("code"),
                error.data.get("request_id"),
            )
            raise

    def build_header(self, validated_request_data):
        # 不透传入站用户凭据，也不替换成租户管理员；token 属于 system 注册的全租户应用。
        headers = {
            "X-Bkapi-Authorization": json.dumps(
                {"bk_app_code": settings.APP_CODE, "bk_app_secret": settings.SECRET_KEY}
            )
        }
        if self.use_multi_tenant_mode():
            headers[TENANT_ID_HEADER] = settings.SYSTEM_TENANT_ID
        return headers

    def before_request(self, kwargs):
        # 不允许随重定向转发应用凭据。
        kwargs.update(allow_redirects=False, verify=True)
        return kwargs


class DirectAuthResource(IAMV4BaseResource):
    name = gettext_lazy("IAM V4 直接鉴权")
    action = "/api/v1/open/rbac/authorization/systems/{system_id}/auth/"
    method = "POST"
    url_keys = ["system_id"]
    RequestSerializer = DirectAuthRequestSerializer


class DirectAuthByResourcesResource(IAMV4BaseResource):
    name = gettext_lazy("IAM V4 批量资源直接鉴权")
    action = "/api/v1/open/rbac/authorization/systems/{system_id}/auth-by-resources/"
    method = "POST"
    url_keys = ["system_id"]
    RequestSerializer = DirectAuthByResourcesRequestSerializer


class ListAuthorizedResourceResource(IAMV4BaseResource):
    name = gettext_lazy("IAM V4 获取有权限的资源实例列表")
    action = "/api/v1/open/rbac/authorization/systems/{system_id}/relation/authorized-resources/"
    method = "POST"
    url_keys = ["system_id"]
    RequestSerializer = ListAuthorizedResourceRequestSerializer


class GeneratePermApplyUrlResource(IAMV4BaseResource):
    name = gettext_lazy("IAM V4 生成权限申请链接")
    action = "/api/v1/open/application/permission-apply-urls/"
    method = "POST"
    RequestSerializer = GeneratePermApplyUrlRequestSerializer


class BatchCreateRoleResource(IAMV4BaseResource):
    name = gettext_lazy("IAM V4 批量创建角色")
    action = "/api/v1/open/rbac/model/systems/{system_id}/roles/"
    method = "POST"
    url_keys = ["system_id"]
    RequestSerializer = BatchCreateRoleRequestSerializer

    def before_request(self, kwargs: dict) -> dict:
        body = kwargs.get("json")
        if isinstance(body, dict):
            kwargs["json"] = body.get("roles", [])
        return kwargs


class DeleteRoleResource(IAMV4BaseResource):
    name = gettext_lazy("IAM V4 删除角色")
    action = "/api/v1/open/rbac/model/systems/{system_id}/roles/{role_id}/"
    method = "DELETE"
    url_keys = ["system_id", "role_id"]
    RequestSerializer = DeleteRoleRequestSerializer

    def parse_response(self, response):
        if response.status_code == 204 and not response.content:
            response.raise_for_status()
            return None
        return super().parse_response(response)


class AddAuthorizationResource(IAMV4AuthorizationResource):
    name = gettext_lazy("IAM V4 角色授权")
    action = "/api/v1/open/rbac/mgmt/systems/{system_id}/authorizations/"
    method = "POST"
    url_keys = ["system_id"]
    RequestSerializer = AddAuthorizationRequestSerializer


class RevokeAuthorizationResource(IAMV4AuthorizationResource):
    name = gettext_lazy("IAM V4 撤销角色授权")
    action = "/api/v1/open/rbac/mgmt/systems/{system_id}/authorizations/"
    method = "DELETE"
    url_keys = ["system_id"]
    RequestSerializer = RevokeAuthorizationRequestSerializer

    def parse_response(self, response):
        if response.status_code == 204 and not response.content:
            response.raise_for_status()
            return None
        return super().parse_response(response)


class ListAuthorizationSubjectResource(IAMV4OperatorResource):
    name = gettext_lazy("IAM V4 查询角色授权用户列表")
    action = "/api/v1/open/rbac/mgmt/systems/{system_id}/authorizations/query-subject/"
    method = "POST"
    url_keys = ["system_id"]
    RequestSerializer = ListAuthorizationSubjectRequestSerializer
