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

from client_throttler import Throttler, ThrottlerConfig
from django.conf import settings
from django.utils.translation import gettext_lazy

from api.constants import APIProvider
from api.domains import APIGW_ENABLED, BK_ITSM_API_URL
from api.utils import get_endpoint
from core.bk_api_base import AuditBkApiResource


class BKITSM(AuditBkApiResource, abc.ABC):
    module_name = "bk_itsm"
    platform_authorization = True
    # 读写分桶：读操作（查状态/服务）一把桶、写操作（建单/操作）一把桶。
    # 链式 process_one_risk 与补偿走同一 perform_request，天然同 key，禁止两套限流。
    throttle_scope = "read"

    @property
    def use_admin_username(self):
        return self.platform_authorization

    @property
    def base_url(self):
        if self.use_multi_tenant_mode():
            return get_endpoint(settings.BK_ITSM_APIGW_NAME, APIProvider.APIGW, stage="prod")
        return BK_ITSM_API_URL

    def perform_request(self, validated_request_data):
        return Throttler(
            config=ThrottlerConfig(
                func=super().perform_request,
                key=f"{self.__module__}.{self.throttle_scope}",
                rate=settings.ITSM_API_RATE_LIMIT,
            )
        )(validated_request_data)


class GetServices(BKITSM):
    name = gettext_lazy("服务列表查询")
    method = "GET"

    @property
    def action(self):
        if self.use_multi_tenant_mode():
            return "/v2/itsm/get_services/"
        return "/get_services/" if not APIGW_ENABLED else "/v2/itsm/get_services/"


class GetServiceDetail(BKITSM):
    name = gettext_lazy("获取服务详情")
    method = "GET"

    @property
    def action(self):
        if self.use_multi_tenant_mode():
            return "/v2/itsm/get_service_detail/"
        return "/get_service_detail/" if not APIGW_ENABLED else "/v2/itsm/get_service_detail/"


class CreateTicket(BKITSM):
    throttle_scope = "write"
    name = gettext_lazy("创建单据")
    method = "POST"

    @property
    def action(self):
        if self.use_multi_tenant_mode():
            return "/v2/itsm/create_ticket/"
        return "/create_ticket/" if not APIGW_ENABLED else "/v2/itsm/create_ticket/"


class GetTicketStatus(BKITSM):
    name = gettext_lazy("单据状态查询")
    method = "GET"

    @property
    def action(self):
        if self.use_multi_tenant_mode():
            return "/v2/itsm/get_ticket_status/"
        return "/get_ticket_status/" if not APIGW_ENABLED else "/v2/itsm/get_ticket_status/"


class GetTicketInfo(BKITSM):
    """按 sn 获取含 create_at、end_at 的工单详情。"""

    name = gettext_lazy("获取单据详情")
    method = "GET"

    @property
    def action(self):
        if self.use_multi_tenant_mode():
            return "/v2/itsm/get_ticket_info/"
        return "/get_ticket_info/" if not APIGW_ENABLED else "/v2/itsm/get_ticket_info/"


class TicketApproveResult(BKITSM):
    name = gettext_lazy("查询审批结果")
    method = "POST"

    @property
    def action(self):
        if self.use_multi_tenant_mode():
            return "/v2/itsm/ticket_approval_result/"
        return "/ticket_approval_result/" if not APIGW_ENABLED else "/v2/itsm/ticket_approval_result/"


class OperateTicket(BKITSM):
    throttle_scope = "write"
    name = gettext_lazy("操作单据")
    method = "POST"

    @property
    def action(self):
        if self.use_multi_tenant_mode():
            return "/v2/itsm/operate_ticket/"
        return "/operate_ticket/" if not APIGW_ENABLED else "/v2/itsm/operate_ticket/"
