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

from typing import Callable, Optional

from bk_resource import api
from django.utils.translation import gettext
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import BasePermission

from apps.feature.constants import FeatureTypeChoices
from apps.feature.handlers import FeatureHandler
from apps.meta.constants import SystemAuditStatusEnum
from apps.meta.models import System
from apps.permission.handlers.actions import ActionEnum
from core.exceptions import PermissionException, ValidationError
from core.models import get_request_username
from services.web.common.caller_permission import (
    extract_caller_context,
    extract_extra_variables,
    should_skip_permission,
)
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
    """调用方资源上下文权限：命中且有权限则整体放行。

    关联对象（current_type / current_object_id）由服务端按实际访问目标确定，
    不接受请求入参声明：否则调用方可复用同一份风险上下文声明任意工具/策略，
    绕过「风险 → 策略 → 工具」的绑定校验。
    """

    def __init__(self, current_type: str, get_instance_id: Callable[[], Optional[str]]):
        self.current_type = current_type
        self.get_instance_id = get_instance_id

    def has_permission(self, request, view):
        username = get_request_username()
        crt, cri = extract_caller_context(request)
        if not crt or not cri:
            # 未携带调用方上下文：交回 AnyOfPermissions 走原有权限校验
            return False
        instance_id = self.get_instance_id()
        if not instance_id:
            # 无法确定实际访问目标：不做上下文放行
            return False
        extras = extract_extra_variables(request)
        # 服务端确定的关联对象覆盖请求声明值
        extras["current_type"] = self.current_type
        extras["current_object_id"] = str(instance_id)
        return should_skip_permission(crt, cri, username, **extras)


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


def active_tool_scope_scenes(scope=None):
    scenes = Scene.objects.filter(status=SceneStatus.ENABLED)
    if scope is None or scope.scope_type == ScopeType.CROSS_SCENE:
        return scenes
    if scope.scope_type == ScopeType.SCENE:
        return scenes.filter(scene_id=scope.scope_id)
    return scenes.none()


def _active_tool_scope_systems(scope):
    systems = System.objects.filter(audit_status=SystemAuditStatusEnum.ACCESSED)
    if scope.scope_type == ScopeType.SYSTEM:
        return systems.filter(system_id=scope.scope_id)
    return systems


def _visible_binding_scope(binding, instances, *, is_scene):
    """对启用实例求工具或来源的结构可见范围，调用方负责用户权限。"""
    is_tool = binding.resource_type == BindingResourceType.TOOL
    visibility = binding.visibility_type
    all_scope = VisibilityScope.ALL_SCENES if is_scene else VisibilityScope.ALL_SYSTEMS
    specific_scope = VisibilityScope.SPECIFIC_SCENES if is_scene else VisibilityScope.SPECIFIC_SYSTEMS
    if binding.binding_type == BindingType.SCENE_BINDING:
        if not (is_scene and is_tool):
            return instances.none()
        visibility = specific_scope
    elif visibility == all_scope or (visibility == VisibilityScope.ALL_VISIBLE and is_tool):
        return instances
    if visibility == specific_scope or (visibility == VisibilityScope.SCENES_AND_SYSTEMS and is_tool):
        if is_scene:
            return instances.filter(scene_id__in=binding.binding_scenes.values("scene_id"))
        return instances.filter(system_id__in=binding.binding_systems.values("system_id"))
    return instances.none()


def get_resource_visible_scenes(resource_type, resource_id, scene_ids):
    """在已选的启用场景中保留资源可见的场景。"""
    if not scene_ids:
        return set()
    binding = ResourceBinding.objects.filter(resource_type=resource_type, resource_id=str(resource_id)).first()
    if binding is None:
        return set()
    return get_binding_visible_scenes(binding, scene_ids)


def get_binding_visible_scenes(binding, scene_ids):
    """调用方已筛选启用场景，使用预取绑定时无需重复查场景。"""
    is_tool = binding.resource_type == BindingResourceType.TOOL
    if binding.binding_type == BindingType.SCENE_BINDING:
        if not is_tool:
            return set()
        visibility = VisibilityScope.SPECIFIC_SCENES
    else:
        visibility = binding.visibility_type
    if visibility == VisibilityScope.ALL_SCENES or (is_tool and visibility == VisibilityScope.ALL_VISIBLE):
        return set(scene_ids)
    if visibility == VisibilityScope.SPECIFIC_SCENES or (is_tool and visibility == VisibilityScope.SCENES_AND_SYSTEMS):
        return set(scene_ids) & {relation.scene_id for relation in binding.binding_scenes.all()}
    return set()


def validate_debug_sample_scope(binding, scope):
    if scope is None:
        return
    instances = active_tool_scope_scenes(scope) if scope.is_scene_scope else _active_tool_scope_systems(scope)
    if not _visible_binding_scope(binding, instances, is_scene=scope.is_scene_scope).exists():
        raise ValidationError(gettext("调试样例的范围与工具可见范围不相容"))


def _require_active_specific_tool_scope(scope):
    if (scope.scope_type == ScopeType.SCENE and not active_tool_scope_scenes(scope).exists()) or (
        scope.scope_type == ScopeType.SYSTEM and not _active_tool_scope_systems(scope).exists()
    ):
        raise PermissionDenied()


def require_tool_management_scope(username, scope_type=None, scope_id=None):
    """平台管理员可配置平台工具，场景管理员只可配置其具体场景。"""
    permission = ScopePermission(username)
    if scope_type:
        scope = ScopeContext(scope_type, scope_id)
        if scope.scope_type == ScopeType.SCENE:
            if permission.check_scope_entry(scope, ActionEnum.MANAGE_SCENE, raise_exception=False):
                return
        _require_active_specific_tool_scope(scope)
    if not permission.permission.has_action_any_permission(ActionEnum.MANAGE_PLATFORM):
        raise PermissionDenied()


def require_debug_tool_scope(username, tool, scope_type, scope_id):
    """已有草稿只可按工具的实际归属进入相应的管理入口。"""
    binding = ResourceBinding.objects.filter(resource_type=BindingResourceType.TOOL, resource_id=tool.uid).first()
    if not binding:
        raise PermissionDenied()
    if binding.binding_type == BindingType.PLATFORM_BINDING:
        require_tool_management_scope(username)
        if scope_type:
            _require_active_specific_tool_scope(ScopeContext(scope_type, scope_id))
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
