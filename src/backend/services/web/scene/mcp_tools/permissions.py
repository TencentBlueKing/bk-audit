# -*- coding: utf-8 -*-
"""场景目录按 IAM 角色确定可见范围。场景内的风险另按风险视图授权。"""

from apps.permission.handlers.actions import ActionEnum
from apps.permission.handlers.service import PermissionService
from services.web.common.constants import ScopeType
from services.web.common.scope_permission import ScopeContext, ScopePermission
from services.web.scene.constants import SceneRole, SceneStatus
from services.web.scene.models import Scene


def visible_scene_roles(username: str) -> dict[int, list[str]]:
    """仅依据 IAM 授权取角色，场景成员快照可能尚未同步。"""
    enabled = Scene.objects.filter(status=SceneStatus.ENABLED)
    if PermissionService(username=username).has_action_any_permission(ActionEnum.MANAGE_PLATFORM):
        return {pk: ["platform_admin"] for pk in enabled.values_list("scene_id", flat=True)}

    scope = ScopeContext(ScopeType.CROSS_SCENE)
    permission = ScopePermission(username)
    managers = set(permission.get_scene_ids(scope, ActionEnum.MANAGE_SCENE))
    users = set(permission.get_scene_ids(scope, ActionEnum.VIEW_SCENE))
    roles = {}
    for pk in enabled.filter(scene_id__in=managers | users).values_list("scene_id", flat=True):
        roles[pk] = []
        if pk in managers:
            roles[pk].append(SceneRole.MANAGER.value)
        if pk in users:
            roles[pk].append(SceneRole.USER.value)
    return roles
