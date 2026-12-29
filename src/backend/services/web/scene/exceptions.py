# -*- coding: utf-8 -*-
from typing import Any, Sequence, TypedDict

from django.utils.translation import gettext_lazy

from apps.exceptions import CoreException


class RelatedResourceDetail(TypedDict):
    resource_type: str
    resource_type_name: str
    resource_id: str


class SceneException(CoreException):
    MODULE_CODE = "08"
    STATUS_CODE = 400


class SceneNotExist(SceneException):
    MESSAGE = gettext_lazy("场景不存在")
    ERROR_CODE = "001"
    STATUS_CODE = 404


class SceneDisabled(SceneException):
    MESSAGE = gettext_lazy("场景已停用")
    ERROR_CODE = "002"


class SceneHasRelatedResources(SceneException):
    MESSAGE = gettext_lazy("场景存在关联资源，无法删除")
    ERROR_CODE = "003"

    def __init__(
        self,
        related_resources: Sequence[RelatedResourceDetail] | None = None,
        *args: object,
        **kwargs: Any,
    ):
        related_resources = list(related_resources or [])
        kwargs.setdefault("data", {"related_resources": related_resources})
        kwargs.setdefault("message", self.build_message(related_resources))
        super().__init__(*args, **kwargs)

    @classmethod
    def build_message(cls, related_resources: Sequence[RelatedResourceDetail]) -> str:
        if not related_resources:
            return str(cls.MESSAGE)
        details = [
            f"{resource['resource_type_name']}({resource['resource_id']})" for resource in related_resources[:10]
        ]
        if len(related_resources) > 10:
            details.append(f"等 {len(related_resources)} 个资源")
        return f"{cls.MESSAGE}，请先删除：{'; '.join(details)}"


class SceneStrategyNotDisabled(SceneException):
    MESSAGE = gettext_lazy("场景绑定的策略未停用，请先手动停用策略后再删除")
    ERROR_CODE = "008"

    def __init__(
        self,
        strategy_ids: Sequence[int] | None = None,
        *args: object,
        **kwargs: Any,
    ):
        strategy_ids = list(strategy_ids or [])
        kwargs.setdefault("data", {"strategy_ids": strategy_ids})
        kwargs.setdefault("message", self.build_message(strategy_ids))
        super().__init__(*args, **kwargs)

    @classmethod
    def build_message(cls, strategy_ids: Sequence[int]) -> str:
        if not strategy_ids:
            return str(cls.MESSAGE)
        return f"{cls.MESSAGE}：{', '.join(str(strategy_id) for strategy_id in strategy_ids[:10])}"


class SceneDispatchRuleNotDisabled(SceneException):
    MESSAGE = gettext_lazy("被策略的分派规则引用的场景不可删除，请先停用对应策略或移除分派规则后再删除")
    ERROR_CODE = "009"

    def __init__(
        self,
        strategy_ids: Sequence[int] | None = None,
        *args: object,
        **kwargs: Any,
    ):
        strategy_ids = list(strategy_ids or [])
        kwargs.setdefault("data", {"strategy_ids": strategy_ids})
        kwargs.setdefault("message", self.build_message(strategy_ids))
        super().__init__(*args, **kwargs)

    @classmethod
    def build_message(cls, strategy_ids: Sequence[int]) -> str:
        if not strategy_ids:
            return str(cls.MESSAGE)
        return f"{cls.MESSAGE}：{', '.join(str(strategy_id) for strategy_id in strategy_ids[:10])}"


class PanelNotExist(SceneException):
    MESSAGE = gettext_lazy("报表不存在")
    ERROR_CODE = "004"
    STATUS_CODE = 404


class PanelCannotDelete(SceneException):
    MESSAGE = gettext_lazy("已上架的报表不可删除")
    ERROR_CODE = "005"


class ToolNotExist(SceneException):
    MESSAGE = gettext_lazy("工具不存在")
    ERROR_CODE = "006"
    STATUS_CODE = 404


class ToolCannotDelete(SceneException):
    MESSAGE = gettext_lazy("已上架的工具不可删除")
    ERROR_CODE = "007"


class ScenePermissionApplicationException(SceneException):
    """场景权限申请异常基类"""

    MODULE_CODE = "08"
    STATUS_CODE = 400


class SceneNotEnabled(ScenePermissionApplicationException):
    MESSAGE = gettext_lazy("场景已停用，无法申请权限")
    ERROR_CODE = "010"


class AlreadyHasPermission(ScenePermissionApplicationException):
    MESSAGE = gettext_lazy("您已拥有该场景的该角色权限，无需重复申请")
    ERROR_CODE = "011"


class ApplicationPending(ScenePermissionApplicationException):
    MESSAGE = gettext_lazy("您已有一条该角色的申请正在审批中，请勿重复申请")
    ERROR_CODE = "012"
    STATUS_CODE = 409


class ApproveServiceNotConfigured(ScenePermissionApplicationException):
    MESSAGE = gettext_lazy("场景权限审批流程未配置，请联系管理员")
    ERROR_CODE = "013"


class MCPSceneNotAccessible(CoreException):
    MODULE_CODE = "27"
    ERROR_CODE = "003"
    STATUS_CODE = 404
    MESSAGE = gettext_lazy("目标场景不存在或不可访问")


class MCPSceneResponseTooLarge(CoreException):
    MODULE_CODE = "27"
    ERROR_CODE = "004"
    STATUS_CODE = 413
    MESSAGE = gettext_lazy("场景元数据响应过大，请调小每页数量、减少场景数量或关闭部分展开项")
