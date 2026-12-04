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
from blueapps.account.components.bk_token.backends import TokenBackend


class AuditTokenBackend(TokenBackend):
    """补齐 blueapps TokenBackend 对已有 staff/superuser 跳过保存 tenant_id 的缺口。

    保持与父类完全一致的 authenticate(request=None, bk_token=None) 签名，
    确保 Django 按参数签名分派时不会把 APIGW 等其它凭据误投递到本后端。
    """

    def authenticate(self, request=None, bk_token=None):
        user = super().authenticate(request=request, bk_token=bk_token)
        if user is None or not getattr(user, "pk", None):
            return user

        tenant_id = getattr(user, "tenant_id", None)
        if not isinstance(tenant_id, str) or not tenant_id:
            return user

        # 仅在数据库持久化值与认证返回不一致时落库，避免重复写库。
        current = type(user).objects.filter(pk=user.pk).values_list("tenant_id", flat=True).first()
        if current is not None and current != tenant_id:
            user.save(update_fields=["tenant_id"])
        return user
