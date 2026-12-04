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

from bk_resource import api
from django.utils.translation import gettext
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import BasePermission

from apps.feature.constants import FeatureTypeChoices
from apps.feature.handlers import FeatureHandler
from apps.permission.handlers.actions import ActionEnum
from core.exceptions import PermissionException, ValidationError
from core.models import get_request_username
from services.web.common.caller_permission import should_skip_permission_from
from services.web.common.constants import BindingResourceType, ScopeType
from services.web.common.scope_permission import (
    ScopeContext,
    ScopeInstancePermission,
    ScopePermission,
)
from services.web.scene.constants import BindingType, SceneStatus, VisibilityScope
from services.web.scene.models import ResourceBinding, Scene
from services.web.tool.exceptions import BkVisionSearchPermissionProhibited
from services.web.tool.models import Tool


class CallerContextPermission(BasePermission):
    """调用方资源上下文权限：命中且有权限则整体放行"""

    def has_permission(self, request, view):
        username = get_request_username()
        return should_skip_permission_from(request, username)


class UseToolPermission(ScopeInstancePermission):
    """检查用户是否拥有使用工具的权限（场景可见性与资源范围；广场展示状态不参与使用鉴权）。

    说明：工具 status 语义为「是否在工具广场展示」，仅影响广场列表/计数，
    不应在使用鉴权中校验 published（避免广场隐藏的工具无法使用/下钻）。
    """

    def __init__(self, *args, **kwargs):
        super().__init__(
            resource_type=BindingResourceType.TOOL,
            *args,
            **kwargs,
        )

    def has_permission(self, request, view) -> bool:
        """工具不存在、绑定场景停用或不可见都返回 400，不带申请链接。"""

        resource_id = str(self._get_instance_id(request, view))
        if Tool.last_version_tool(uid=resource_id) is None:
            raise ValidationError(message=gettext("工具不存在，联系场景管理员"))
        if not self._is_scene_binding_enabled(resource_id):
            raise ValidationError(message=gettext("绑定场景停用或被删除，联系场景管理员"))
        try:
            return super().has_permission(request, view)
        except PermissionException as exc:
            reason = str(exc.args[0] if exc.args else exc.message or "").strip().rstrip("。；;，, ")
            raise ValidationError(message=gettext("%(reason)s，联系场景管理员") % {"reason": reason}) from exc


def get_resource_visible_scenes(resource_type, resource_id, scene_ids):
    """Narrow a preauthorized set of scene IDs to those allowing this resource."""
    if not scene_ids:
        return set()
    binding = ResourceBinding.objects.filter(resource_type=resource_type, resource_id=str(resource_id)).first()
    if binding is None:
        return set()
    if binding.binding_type == BindingType.PLATFORM_BINDING:
        if binding.visibility_type == VisibilityScope.ALL_SCENES:
            return scene_ids
        if binding.visibility_type == VisibilityScope.ALL_VISIBLE and resource_type == BindingResourceType.TOOL:
            return scene_ids
        if binding.visibility_type == VisibilityScope.SPECIFIC_SCENES or (
            binding.visibility_type == VisibilityScope.SCENES_AND_SYSTEMS and resource_type == BindingResourceType.TOOL
        ):
            return set(binding.binding_scenes.filter(scene_id__in=scene_ids).values_list("scene_id", flat=True))
    if binding.binding_type == BindingType.SCENE_BINDING and resource_type == BindingResourceType.TOOL:
        return set(binding.binding_scenes.filter(scene_id__in=scene_ids).values_list("scene_id", flat=True))
    return set()


def require_tool_management_scope(username, scope_type=None, scope_id=None):
    """平台管理员可配置平台工具，场景管理员只可配置其具体场景。"""
    permission = ScopePermission(username)
    if scope_type:
        scope = ScopeContext(scope_type, scope_id)
        if scope.scope_type == ScopeType.SCENE:
            if permission.check_scope_entry(scope, ActionEnum.MANAGE_SCENE, raise_exception=False):
                return
            if not Scene.objects.filter(scene_id=scope.scope_id, status=SceneStatus.ENABLED).exists():
                raise PermissionDenied()
    if not permission.permission.has_action_any_permission(ActionEnum.MANAGE_PLATFORM):
        raise PermissionDenied()


def require_debug_tool_scope(username, tool, scope_type, scope_id):
    """已有草稿只可按工具的实际归属进入相应的管理入口。"""
    binding = ResourceBinding.objects.filter(resource_type=BindingResourceType.TOOL, resource_id=tool.uid).first()
    if not binding:
        raise PermissionDenied()
    if binding.binding_type == BindingType.PLATFORM_BINDING:
        require_tool_management_scope(username)
        return
    if (
        scope_type != ScopeType.SCENE
        or not binding.binding_scenes.filter(
            scene_id=scope_id, scene__is_deleted=False, scene__status=SceneStatus.ENABLED
        ).exists()
    ):
        raise PermissionDenied()
    require_tool_management_scope(username, scope_type, scope_id)


def check_bkvision_share_permission(user_id, share_uid) -> bool:
    """检查bkvision分享权限（受特性开关控制）"""
    if not FeatureHandler(FeatureTypeChoices.CHECK_BKVISION_SHARE_PERMISSION).check():
        return True
    result = api.bk_vision.check_share_auth(
        username=user_id,
        share_uid=share_uid,
    )
    check_result = result.get("check_result")
    if not check_result:
        raise BkVisionSearchPermissionProhibited(user_id, share_uid)
    return True
