# -*- coding: utf-8 -*-
"""
Scope 权限组件

提供统一的 scope 解析、入口校验、资源级校验、资源筛选能力。
业务模块权限需求通过本文件组件承接：
1. ScopeInstancePermission —— 资源实例级鉴权（DRF BasePermission）
2. ScopePermission —— 通用 scope 服务类（业务主调用方式）

"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Tuple

from iam.exceptions import AuthAPIError

from apps.meta.constants import IAM_MANAGER_ROLE
from apps.meta.models import System, SystemRole
from apps.permission.handlers.actions import ActionMeta
from apps.permission.handlers.actions.action import ActionEnum
from apps.permission.handlers.drf import InstancePermission
from apps.permission.handlers.resource_types import ResourceEnum
from apps.permission.handlers.service import PermissionService as Permission
from core.exceptions import PermissionException, ValidationError
from core.models import get_request_username
from services.web.common.constants import (
    BindingResourceType,
    ScopeQueryField,
    ScopeType,
)
from services.web.scene.constants import BindingType, SceneStatus, VisibilityScope
from services.web.scene.models import ResourceBinding, Scene, SceneSystem

# IAM 资源类型 ID 常量（用于判断 action 关联的 resource_type）
_SCENE_RESOURCE_TYPE_ID = ResourceEnum.SCENE.id  # "scene"
_SYSTEM_RESOURCE_TYPE_ID = ResourceEnum.SYSTEM.id  # "system"


def _is_scene_action(action: ActionMeta) -> bool:
    """判断 action 关联的 IAM 资源类型是否包含 scene"""
    return any(rt.id == _SCENE_RESOURCE_TYPE_ID for rt in action.related_resource_types)


def _is_system_action(action: ActionMeta) -> bool:
    """判断 action 关联的 IAM 资源类型是否包含 system"""
    return any(rt.id == _SYSTEM_RESOURCE_TYPE_ID for rt in action.related_resource_types)


# ---------------------------------------------------------------------------
# ScopeContext
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ScopeContext:
    """统一承载 scope_type + scope_id 的轻量上下文

    协议约束（构造时自动校验）：
    - cross_scene / cross_system：scope_id 为空（传了也会被归一化为 None）
    - scene / system：scope_id 必填

    支持两种构造方式：
    1. 直接构造：ScopeContext("scene", "123") / ScopeContext(ScopeType.SCENE, "123")
    2. 从请求解析：ScopeContext.from_request(request)
    """

    scope_type: ScopeType
    scope_id: Optional[str] = None

    def __post_init__(self):
        # --- scope_type 归一化：接受字符串，转为 ScopeType 枚举 ---
        raw_type = self.scope_type
        if isinstance(raw_type, str) and not isinstance(raw_type, ScopeType):
            if raw_type not in ScopeType.values:
                raise ValidationError(f"scope_type 不合法，可选值：{', '.join(ScopeType.values)}")
            object.__setattr__(self, "scope_type", ScopeType(raw_type))

        # --- 协议约束校验 ---
        if self.scope_type in {ScopeType.SCENE, ScopeType.SYSTEM}:
            if not self.scope_id:
                raise ValidationError(f"scope_type={self.scope_type} 时 scope_id 为必传参数")
            if self.scope_type == ScopeType.SCENE:
                try:
                    int(self.scope_id)
                except (TypeError, ValueError):
                    raise ValidationError("scope_type=scene 时 scope_id 必须为合法的场景 ID")
        else:
            # cross_scene / cross_system 不需要 scope_id，归一化为 None
            object.__setattr__(self, "scope_id", None)

    @property
    def is_scene_scope(self) -> bool:
        return self.scope_type in {ScopeType.CROSS_SCENE, ScopeType.SCENE}

    @property
    def is_system_scope(self) -> bool:
        return self.scope_type in {ScopeType.CROSS_SYSTEM, ScopeType.SYSTEM}

    @property
    def is_cross_scope(self) -> bool:
        return self.scope_type in {ScopeType.CROSS_SCENE, ScopeType.CROSS_SYSTEM}

    @classmethod
    def from_request(cls, request, view=None) -> "ScopeContext":
        """从 DRF / Django 请求中解析 scope 协议

        兼容 DRF Request（query_params）和 Django WSGIRequest（GET）。
        优先从 query_params/GET 获取，再从 request.data 获取。

        校验逻辑统一委托给 __post_init__。
        """
        params = getattr(request, "query_params", None) or getattr(request, "GET", {})
        data = getattr(request, "data", {})

        scope_type = params.get(ScopeQueryField.SCOPE_TYPE) or data.get(ScopeQueryField.SCOPE_TYPE)
        scope_id = params.get(ScopeQueryField.SCOPE_ID) or data.get(ScopeQueryField.SCOPE_ID)

        if not scope_type:
            raise ValidationError(f"{ScopeQueryField.SCOPE_TYPE} 为必传参数")

        return cls(scope_type=scope_type, scope_id=scope_id)


# ---------------------------------------------------------------------------
# ScopePermission — 通用 scope 服务类
# ---------------------------------------------------------------------------


class ScopePermission:
    """通用 scope 权限服务类

    职责：
    1. scope 合法性校验（check_scope_entry）
    2. scope 下可访问场景/系统实例集合回收（get_scene_ids / get_system_ids）
    3. 通用资源可见范围交集判断（check_resource_permission）

    实例挂载在 request.scope_permission 上，生命周期为单次请求。

    业务侧常见使用场景：
    - 入口鉴权：场景页进入"策略列表""规则管理"，系统页进入"系统检索""系统诊断"
    - 数据过滤：列表页根据当前 scope 只返回当前用户有权看到的 scene / system / 资源
    - 资源消费：详情页、执行页、切换启停等操作前，判断某个绑定资源是否对当前用户可见

    **方向约束策略：**
    get_scene_ids / get_system_ids 不再 raise，而是当 scope 方向不匹配时返回空集合。
    例如 get_scene_ids(scope=ScopeContext(CROSS_SYSTEM)) → []。
    这样入口不限制 scope_type，由数据筛选层决定返回什么。
    """

    def __init__(self, username: str):
        self.username = username
        self.permission = Permission(username=username)
        self._is_platform_admin: Optional[bool] = None
        # 请求级缓存：key 为 (scope_type, scope_id, action_id)
        self._scene_ids_cache: Dict[Tuple[ScopeType, Optional[str], str], List[int]] = {}
        self._system_ids_cache: Dict[Tuple[ScopeType, Optional[str], str], List[str]] = {}

    # ------------------------------------------------------------------
    # 内部工具方法
    # ------------------------------------------------------------------

    @staticmethod
    def _validate_scope_action(scope_type: ScopeType, action: ActionMeta) -> None:
        """校验 action 的 related_resource_types 与 scope_type 方向是否匹配"""
        if scope_type in {ScopeType.CROSS_SCENE, ScopeType.SCENE}:
            if not _is_scene_action(action):
                raise ValueError(f"action={action.id} 的 related_resource_types 不包含 scene，" f"不能用于场景方向的 scope")
        elif scope_type in {ScopeType.CROSS_SYSTEM, ScopeType.SYSTEM}:
            if not _is_system_action(action):
                raise ValueError(f"action={action.id} 的 related_resource_types 不包含 system，" f"不能用于系统方向的 scope")

    @staticmethod
    def _validate_binding_type(
        scope: ScopeContext,
        binding_type: Optional[BindingType] = None,
    ):
        """仅校验 binding_type 与 scope 方向是否匹配。"""
        if scope.is_system_scope and binding_type == BindingType.SCENE_BINDING:
            raise ValueError("系统方向 scope 不支持 binding_type=scene_binding 过滤")

    # ------------------------------------------------------------------
    # 能力一：入口校验（内部能力）
    # ------------------------------------------------------------------

    def check_scope_entry(
        self,
        scope: ScopeContext,
        action: ActionMeta,
        raise_exception: bool = True,
    ) -> bool:
        """校验用户在指定 scope + action 下是否有入口权限。

        只适用于 action.related_resource_types 包含 scene 或 system 的 action。

        业务侧常见使用场景：
        - `cross_scene + LIST_STRATEGY`：用户进入场景维度的策略列表页，只要对任一场景有查看权限即可放行入口
        - `scene + MANAGE_SCENE`：用户进入某个具体场景的配置/管理页，需要对该场景实例具备权限
        - `cross_system/system + VIEW_SYSTEM`：用户进入系统视角的检索或诊断能力页，支持 IAM 与本地系统负责人双通道

        路由逻辑：
        - cross_scene: 宽松策略 has_action_any_permission
        - cross_system: IAM + 本地 managers 双通道
        - scene: IAM is_allowed 实例级，且场景仍启用
        - system: IAM is_allowed + 本地 managers 实例级
        """
        self._validate_scope_action(scope.scope_type, action)

        result = False

        if scope.scope_type == ScopeType.CROSS_SCENE:
            result = self.permission.has_action_any_permission(action)

        elif scope.scope_type == ScopeType.CROSS_SYSTEM:
            # 双通道：IAM 或 本地 managers
            iam_result = self.permission.has_action_any_permission(action)
            local_result = bool(System.get_managed_system_ids(self.username))
            result = iam_result or local_result

        elif scope.scope_type == ScopeType.SCENE:
            resource = ResourceEnum.SCENE.create_instance(scope.scope_id)
            result = (
                self.permission.is_allowed(action, [resource], raise_exception=False)
                and Scene.objects.filter(scene_id=scope.scope_id, status=SceneStatus.ENABLED).exists()
            )

        elif scope.scope_type == ScopeType.SYSTEM:
            # 双通道：IAM 或 本地 managers
            resource = ResourceEnum.SYSTEM.create_instance(scope.scope_id)
            iam_result = self.permission.is_allowed(action, [resource], raise_exception=False)
            local_result = System.is_manager(scope.scope_id, self.username)
            result = iam_result or local_result

        if not result and raise_exception:
            apply_data, apply_url = self.permission.get_apply_data([action])
            raise PermissionException(
                action_name=action.name,
                apply_url=apply_url,
                permission=apply_data,
            )

        return result

    # ------------------------------------------------------------------
    # 能力二：资源级校验（对齐 ResourceBinding 架构）
    # ------------------------------------------------------------------

    def check_resource_permission(
        self,
        resource_type: BindingResourceType,
        resource_id: str,
        raise_exception: bool = True,
        scope: Optional[ScopeContext] = None,
    ) -> bool:
        """校验用户能否消费指定资源。

        未传 scope 时，遍历用户所有有权限的场景和系统。
        传入 scope 时，仅检查该范围内的资源可见性。

        业务侧常见使用场景：
        - 用户点开某个处理套餐、面板、工具详情前，先判断该资源是否在自己的可见范围内
        - 用户对某个资源执行启停、编辑、删除等实例操作前，先做一次资源消费权限校验
        """
        scene_ids = self.get_scene_ids(scope, ActionEnum.VIEW_SCENE) if scope else self._get_all_scene_ids()
        system_ids = self.get_system_ids(scope, ActionEnum.VIEW_SYSTEM) if scope else self._get_all_system_ids()
        result = self._check_visibility_intersection(resource_type, resource_id, scene_ids, system_ids)

        if not result and raise_exception:
            raise PermissionException(
                action_name=f"访问资源({resource_type}:{resource_id})",
                apply_url="",
                permission={},
            )

        return result

    def _get_all_scene_ids(self) -> List[int]:
        """获取用户有 VIEW_SCENE 权限的所有场景 ID（内部复用缓存）"""
        return self.get_scene_ids(ScopeContext(ScopeType.CROSS_SCENE), ActionEnum.VIEW_SCENE)

    def _get_all_system_ids(self) -> List[str]:
        """获取用户有 VIEW_SYSTEM 权限的所有系统 ID（内部复用缓存）"""
        return self.get_system_ids(ScopeContext(ScopeType.CROSS_SYSTEM), ActionEnum.VIEW_SYSTEM)

    def _check_visibility_intersection(
        self,
        resource_type: BindingResourceType,
        resource_id: str,
        scene_ids: List[int],
        system_ids: List[str],
    ) -> bool:
        """校验资源的授权范围与用户可消费范围是否有交集。"""
        if not system_ids and not scene_ids:
            # 没有任一 scope 权限时，任何资源都不可见
            return False

        binding = ResourceBinding.objects.filter(
            resource_type=resource_type,
            resource_id=str(resource_id),
        ).first()
        if not binding:
            # 不存在绑定关系，直接返回 False
            return False

        return self.check_binding_visibility(binding, scene_ids, system_ids)

    @staticmethod
    def check_binding_visibility(binding, scene_ids, system_ids):
        """对单个或已批量预取的绑定应用同一套可见性规则。"""
        if not binding or not (scene_ids or system_ids):
            return False
        if binding.binding_type == BindingType.SCENE_BINDING:
            visibility = VisibilityScope.SPECIFIC_SCENES
        else:
            visibility = binding.visibility_type
            if binding.binding_type == BindingType.PLATFORM_BINDING and visibility == VisibilityScope.ALL_VISIBLE:
                return True
        if visibility == VisibilityScope.ALL_SCENES:
            return bool(scene_ids)
        if visibility == VisibilityScope.ALL_SYSTEMS:
            return bool(system_ids)
        if scene_ids and visibility in {VisibilityScope.SPECIFIC_SCENES, VisibilityScope.SCENES_AND_SYSTEMS}:
            links = getattr(binding, "nondeleted_scene_links", None)
            if links is None:
                bound_scene_ids = binding.binding_scenes.filter(scene__is_deleted=False).values_list(
                    "scene_id", flat=True
                )
            else:
                bound_scene_ids = (link.scene_id for link in links)
            if set(scene_ids).intersection(bound_scene_ids):
                return True
        if system_ids and visibility in {VisibilityScope.SPECIFIC_SYSTEMS, VisibilityScope.SCENES_AND_SYSTEMS}:
            return bool(set(system_ids).intersection(link.system_id for link in binding.binding_systems.all()))
        return False

    def prefetch_specific_scopes(self, scopes, *, active_scene_names):
        """批量填充具体范围的 IAM 和本地系统负责人权限缓存。"""
        for action, contexts in scopes:
            scene_scopes = [scope for scope in contexts if scope.scope_type == ScopeType.SCENE]
            system_scopes = [scope for scope in contexts if scope.scope_type == ScopeType.SYSTEM]
            if scene_scopes:
                resources = [
                    ResourceEnum.SCENE.create_simple_instance(
                        scope.scope_id, {"id": str(scope.scope_id), "name": active_scene_names[int(scope.scope_id)]}
                    )
                    for scope in scene_scopes
                    if int(scope.scope_id) in active_scene_names
                ]
                allowed = self._batch_allowed(action, resources)
                for scope in scene_scopes:
                    self._scene_ids_cache[(scope.scope_type, scope.scope_id, action.id)] = (
                        [int(scope.scope_id)] if str(scope.scope_id) in allowed else []
                    )
            if system_scopes:
                system_ids = [scope.scope_id for scope in system_scopes]
                names = dict(System.objects.filter(system_id__in=system_ids).values_list("system_id", "name"))
                resources = [
                    ResourceEnum.SYSTEM.create_simple_instance(
                        system_id, {"id": str(system_id), "name": names.get(system_id, str(system_id))}
                    )
                    for system_id in system_ids
                ]
                allowed = self._batch_allowed(action, resources)
                allowed.update(System.get_managed_system_ids(self.username))
                # 与 System.is_manager 一致，V3 兼容尚未入库的系统，V4 忽略为回切保留的旧角色。
                allowed.update(
                    SystemRole.for_current_backend()
                    .filter(
                        system_id__in=system_ids,
                        username=self.username,
                        role=IAM_MANAGER_ROLE,
                    )
                    .values_list("system_id", flat=True)
                )
                for scope in system_scopes:
                    self._system_ids_cache[(scope.scope_type, scope.scope_id, action.id)] = (
                        [scope.scope_id] if scope.scope_id in allowed else []
                    )

    def _batch_allowed(self, action, resources):
        if len(resources) == 1:
            return (
                {str(resources[0].id)}
                if self.permission.is_allowed(action, resources, raise_exception=False)
                else set()
            )
        if not resources:
            return set()
        try:
            matrix = self.permission.batch_is_allowed([action], [[resource] for resource in resources])
        except AuthAPIError:
            return set()
        return {str(resource.id) for resource in resources if matrix.get(str(resource.id), {}).get(action.id, False)}

    # ------------------------------------------------------------------
    # 能力三：资源筛选（业务主调用方式）
    # ------------------------------------------------------------------

    def get_scene_ids(
        self,
        scope: ScopeContext,
        action: ActionMeta,
    ) -> List[int]:
        """返回当前用户在指定 scope 下可访问的场景 ID 集合。

        - cross_scene: 返回用户有 action 权限的所有场景 ID
        - scene(scope_id=N): 校验用户在 scene=N 上有 action 权限，通过则返回 [N]
        - 系统方向 scope（cross_system / system）：返回空列表（方向不匹配不报错）

        业务侧常见使用场景：
        - 策略列表、规则列表、处理套餐列表按当前用户可见场景做过滤
        - 某个接口传 `scope_type=scene&scope_id=123` 时，先确认用户是否能访问场景 123，再继续查询

        结果缓存在请求级 _scene_ids_cache 中。

        无权限时返回空列表；需要抛出权限申请异常的入口应调用 check_scope_entry。
        """
        # 方向不匹配 → 空返回
        if not scope.is_scene_scope:
            return []

        cache_key = (scope.scope_type, scope.scope_id, action.id)
        if cache_key in self._scene_ids_cache:
            return self._scene_ids_cache[cache_key]

        result: List[int] = []

        if scope.scope_type == ScopeType.CROSS_SCENE:
            resource_ids = self.permission.get_authorized_resource_ids(action, ResourceEnum.SCENE.id)
            if resource_ids:
                scene_qs = Scene.objects.filter(scene_id__in=resource_ids, status=SceneStatus.ENABLED)
            else:
                scene_qs = None
            if scene_qs is not None:
                result = list(scene_qs.values_list("scene_id", flat=True))
            else:
                result = []

        elif scope.scope_type == ScopeType.SCENE:
            # 实例级校验
            resource = ResourceEnum.SCENE.create_instance(scope.scope_id)
            if (
                self.permission.is_allowed(action, [resource], raise_exception=False)
                and Scene.objects.filter(scene_id=scope.scope_id, status=SceneStatus.ENABLED).exists()
            ):
                result = [int(scope.scope_id)]

        self._scene_ids_cache[cache_key] = result
        return result

    def get_system_ids(
        self,
        scope: ScopeContext,
        action: ActionMeta,
    ) -> List[str]:
        """返回当前用户在指定 scope 下可访问的系统 ID 集合。

        系统权限双通道：IAM + 本地 managers_list，两者取并集。
        - 场景方向 scope（cross_scene / scene）：返回空列表（方向不匹配不报错）

        业务侧常见使用场景：
        - 系统检索、系统列表、系统诊断面板按当前用户可见系统做过滤
        - 某个接口传 `scope_type=system&scope_id=bk_monitor` 时，确认用户能访问该系统后再放行后续查询

        结果缓存在请求级 _system_ids_cache 中。

        无权限时返回空列表；需要抛出权限申请异常的入口应调用 check_scope_entry。
        """
        # 方向不匹配 → 空返回
        if not scope.is_system_scope:
            return []

        cache_key = (scope.scope_type, scope.scope_id, action.id)
        if cache_key in self._system_ids_cache:
            return self._system_ids_cache[cache_key]

        result_set: set = set()

        if scope.scope_type == ScopeType.CROSS_SYSTEM:
            # IAM 通道
            resource_ids = self.permission.get_authorized_resource_ids(action, ResourceEnum.SYSTEM.id)
            if resource_ids:
                result_set |= set(System.objects.filter(system_id__in=resource_ids).values_list("system_id", flat=True))

            # 本地 managers 通道（使用 Model 便捷方法，单条 SQL）
            local_ids = set(System.get_managed_system_ids(self.username))
            result_set |= local_ids

        elif scope.scope_type == ScopeType.SYSTEM:
            # 实例级双通道
            resource = ResourceEnum.SYSTEM.create_instance(scope.scope_id)
            iam_result = self.permission.is_allowed(action, [resource], raise_exception=False)
            local_result = System.is_manager(scope.scope_id, self.username)

            if iam_result or local_result:
                result_set.add(scope.scope_id)

        result = list(result_set)
        self._system_ids_cache[cache_key] = result
        return result

    def get_system_ids_for_scope(
        self,
        scope: ScopeContext,
    ) -> List[str]:
        """统一返回当前 scope 下可访问的系统 ID 列表（包括场景下授权的系统）。

        - cross_scene / scene → 先 get_scene_ids(VIEW_SCENE) → SceneSystem 反查系统 ID
        - cross_system / system → 直接 get_system_ids(VIEW_SYSTEM)
        """
        if scope.is_scene_scope:
            scene_ids = self.get_scene_ids(scope, ActionEnum.VIEW_SCENE)
            if not scene_ids:
                return []
            scene_systems = SceneSystem.objects.filter(scene_id__in=scene_ids, scene__is_deleted=False)
            if scene_systems.filter(is_all_systems=True).exists():
                return list(System.objects.exclude(system_id="").values_list("system_id", flat=True).distinct())
            return list(scene_systems.exclude(system_id="").values_list("system_id", flat=True).distinct())
        else:
            return self.get_system_ids(scope, ActionEnum.VIEW_SYSTEM)


# ---------------------------------------------------------------------------
# ScopeInstancePermission — DRF 资源实例级鉴权
# ---------------------------------------------------------------------------


class ScopeInstancePermission(InstancePermission):
    """资源实例级鉴权基类。

    各模块继承后配置 resource_type / resource_id_field。
    只服务于通过 ResourceBinding + visibility 管理可见性的平台级资源（panel、tool、处理套餐等）。

    业务侧常见使用场景：
    - 资源详情、编辑、删除、启停等"URL 上已经带了资源 ID"的实例接口
    - 不适合资源列表接口；列表接口应该先按 scope 过滤出可见资源集合，而不是对不存在的单个实例做鉴权

    使用示例：
        panel_scope_permission = ScopeInstancePermission(BindingResourceType.PANEL)
    """

    def __init__(
        self,
        resource_type: BindingResourceType,
        status_getter: Optional[Callable[[str], Optional[str]]] = None,
        published_status: Optional[str] = None,
        *args,
        **kwargs,
    ):
        self.resource_type = resource_type
        self.status_getter = status_getter
        self.published_status = published_status
        super().__init__(*args, **kwargs)

    def _get_binding(self, resource_id: str) -> Optional[ResourceBinding]:
        return ResourceBinding.objects.filter(
            resource_type=self.resource_type,
            resource_id=str(resource_id),
        ).first()

    def _is_resource_manager_exception(self, username: str, resource_id: str) -> bool:
        binding = self._get_binding(resource_id)
        if not binding:
            return False

        permission = Permission(username=username)
        if binding.binding_type == BindingType.PLATFORM_BINDING:
            return permission.has_action_any_permission(ActionEnum.MANAGE_PLATFORM)

        if binding.binding_type == BindingType.SCENE_BINDING:
            scene_ids = list(binding.binding_scenes.filter(scene__is_deleted=False).values_list("scene_id", flat=True))
            return any(
                permission.is_allowed(
                    ActionEnum.MANAGE_SCENE,
                    [ResourceEnum.SCENE.create_instance(scene_id)],
                    raise_exception=False,
                )
                for scene_id in scene_ids
            )
        return False

    def _is_scene_binding_enabled(self, resource_id: str) -> bool:
        binding = self._get_binding(resource_id)
        if not binding or binding.binding_type != BindingType.SCENE_BINDING:
            return True

        scene_ids = list(binding.binding_scenes.filter(scene__is_deleted=False).values_list("scene_id", flat=True))
        if not scene_ids:
            return False
        return Scene.objects.filter(scene_id__in=scene_ids, status=SceneStatus.ENABLED).exists()

    def _is_resource_published(self, resource_id: str) -> bool:
        if not self.status_getter or self.published_status is None:
            return True

        return self.status_getter(str(resource_id)) == self.published_status

    def has_permission(self, request, view) -> bool:
        resource_id = str(self._get_instance_id(request, view))
        username = get_request_username()

        if not self._is_scene_binding_enabled(resource_id):
            return False

        if self._is_resource_manager_exception(username, resource_id):
            return True

        if not self._is_resource_published(resource_id):
            return False

        scope_perm = ScopePermission(username)
        return scope_perm.check_resource_permission(
            resource_type=self.resource_type,
            resource_id=resource_id,
            raise_exception=True,
        )
