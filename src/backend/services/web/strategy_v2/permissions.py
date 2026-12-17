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

from bk_resource.tasks import run_perform_request
from bk_resource.utils.request import get_local_username
from blueapps.utils.request_provider import get_local_request
from celery import current_app

from apps.permission.handlers.actions import ActionEnum
from apps.permission.handlers.service import PermissionService
from core.exceptions import PermissionException
from services.web.scene.constants import BindingType, ResourceVisibilityType
from services.web.scene.models import ResourceBinding
from services.web.strategy_v2.constants import StrategyStatusChoices
from services.web.strategy_v2.models import Strategy


def get_strategy_binding_type(strategy: Strategy) -> str | None:
    binding_type = (
        ResourceBinding.objects.filter(
            resource_type=ResourceVisibilityType.STRATEGY,
            resource_id=str(strategy.strategy_id),
        )
        .values_list("binding_type", flat=True)
        .first()
    )
    if binding_type is None and strategy.status == StrategyStatusChoices.DRAFT:
        # 发布分支的全局草稿直到首次提交才创建绑定。
        return BindingType.PLATFORM_BINDING
    return binding_type


def get_platform_strategy_operator() -> str:
    """读取已认证的请求身份，或 SDK 写入当前 Resource 任务上下文的提交者。"""
    request = get_local_request()
    if request is not None:
        user = getattr(request, "user", None)
        if getattr(user, "is_authenticated", False) and getattr(user, "username", None):
            return user.username
    elif getattr(current_app.current_worker_task, "name", None) == run_perform_request.name:
        username = get_local_username()
        if username:
            return username
    raise PermissionException(action_name=ActionEnum.MANAGE_PLATFORM.name, permission=[])


def require_platform_strategy_permission(binding_type: str | None) -> None:
    if binding_type != BindingType.PLATFORM_BINDING:
        return
    operator = get_platform_strategy_operator()
    request = get_local_request()
    permission = PermissionService(request=request) if request is not None else PermissionService(username=operator)
    permission.is_allowed(action=ActionEnum.MANAGE_PLATFORM, raise_exception=True)
