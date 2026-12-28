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

from blueapps.utils.request_provider import get_local_request
from django.conf import settings

from core.exceptions import AppPermissionDenied
from core.tenant import (
    TENANT_ID_HEADER,
    get_bk_tenant_id,
    normalize_tenant_id,
    use_multi_tenant_mode,
)


def get_app_info(request=None):
    """
    获取 APIGW 已认证的应用，并在多租户下校验目标与实例是否一致。
    """

    # 开发环境忽略校验
    if settings.RUN_MODE == "DEVELOP":
        return

    try:
        request = request or get_local_request()
        app = request.app
        if not app.verified:
            raise AppPermissionDenied()
        if use_multi_tenant_mode():
            target_tenant = normalize_tenant_id(request.headers.get(TENANT_ID_HEADER))
            instance_tenant = get_bk_tenant_id()
            if not target_tenant or target_tenant != instance_tenant:
                raise AppPermissionDenied()
            # 普通应用只能访问 JWT 中的归属租户。全租户应用由网关授权，租户头只用于核对目标实例。
            app_tenant = normalize_tenant_id(app.tenant_id)
            if app.tenant_mode != "global" and app_tenant != target_tenant:
                raise AppPermissionDenied()
        return app
    except (IndexError, AttributeError):
        raise AppPermissionDenied()


def is_product() -> bool:
    """
    判断是否为生产模式
    """

    return settings.RUN_MODE == "PRODUCT"
