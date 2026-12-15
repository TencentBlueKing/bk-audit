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

TENANT_ID_HEADER = "X-Bk-Tenant-Id"


def use_multi_tenant_mode() -> bool:
    """统一的多租户模式判断, 取值 1/true/yes/on 视为开启。"""
    return str(getattr(settings, "BKPAAS_MULTI_TENANT_MODE", False)).lower() in (
        "1",
        "true",
        "yes",
        "on",
    )


def normalize_tenant_id(value) -> str:
    """标准化租户 ID（去首尾空白并转小写），非字符串或空白返回空字符串。"""
    return value.strip().lower() if isinstance(value, str) else ""


def get_bk_tenant_id() -> str:
    """获取当前实例绑定的租户 ID"""
    return normalize_tenant_id(getattr(settings, "BK_TENANT_ID", ""))
