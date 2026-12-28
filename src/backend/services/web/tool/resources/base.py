"""工具资源共用的绑定、可见性与接口配置。"""

import abc
from collections import defaultdict
from typing import List

from bk_resource import Resource, resource
from bk_resource.utils.common_utils import get_md5
from django.utils.translation import gettext_lazy
from rest_framework import serializers as drf_serializers

from apps.audit.resources import AuditMixinResource
from apps.meta.models import EnumMappingRelatedType
from apps.permission.handlers.actions import ActionEnum
from services.web.common.scope_permission import ScopeContext, ScopePermission
from services.web.scene.binding_validation import assert_binding_relation_integrity
from services.web.scene.constants import (
    BindingType,
    PanelStatus,
    ResourceVisibilityType,
)
from services.web.scene.filters import CompositeScopeFilter
from services.web.scene.models import (
    ResourceBinding,
    ResourceBindingScene,
    ResourceBindingSystem,
)
from services.web.tool.constants import (
    ApiToolConfig,
    TableFieldTypeConfig,
    ToolTypeEnum,
    api_tool_has_dynamic_fields,
)
from services.web.tool.data_sources import ToolDataSources
from services.web.tool.exceptions import (
    ToolUsedByStrategyCannotDelete,
    ToolUsedByStrategyCannotDisable,
)
from services.web.tool.models import Tool
from services.web.tool.tool import get_blocking_strategy_names

SINGLE_PERSON_GUIDE = "单选人员选择器 single_person_select 非空时只传一个 RTX 字符串，不接受非空数组或逗号分隔的多人值。"


FORM_INPUT_GUIDE = "表单可直接提交组件原值。缺省、null、空白字符串表示未填，人员、下拉和时间范围还可传空数组。时间范围两端均空表示未填，单端为空报错。必填项在执行时校验，选填空值不回填、不发送。"


UPSTREAM_GUIDE = (
    "三方 JSON 默认原样返回，接入方须避免回显凭据。同步和单步调试的三方失败仍返回 HTTP 200、result=true、code=0，"
    "外层 message 优先取 error.message，其次取 message。异步任务失败见执行记录 message。"
)

EXECUTION_ERRORS = {
    "400": "请求参数无效",
    "403": "需要登录或当前用户没有访问权限",
    "404": "工具、执行记录、文件或数据源不存在或不可见",
    "501": "当前调用入口不支持所请求的扩展执行能力",
}


class ToolBase(AuditMixinResource, abc.ABC):
    tags = ["Tool"]

    @staticmethod
    def _validate_tool_publication(tool, new_status, binding):
        if new_status != PanelStatus.PUBLISHED or tool.status == PanelStatus.PUBLISHED:
            return
        if tool.tool_type == ToolTypeEnum.API and api_tool_has_dynamic_fields(tool.config):
            ToolDataSources.for_management(tool.namespace, None).validate_config(tool.config, tool_binding=binding)

    def updatel_enum_mappings(
        self,
        enum_mapping: dict,
        tool_uid: str,
        field_name: str,
    ):
        """
        Generate immutable collection_id based on tool_id, field_category, and field_name,
        then batch update enum mappings.
        """
        # override collection_id to ensure uniqueness and immutability
        enum_mapping['collection_id'] = f"tool_{tool_uid}_output_fields_{field_name}"
        enum_mapping['related_object_id'] = tool_uid
        enum_mapping['related_type'] = EnumMappingRelatedType.TOOL.value
        resource.meta.batch_update_enum_mappings(**enum_mapping)

    def deletel_enum_mappings(self, tool_uid: str):
        collection_ids = resource.meta.get_enum_mappings_relation(
            related_object_id=tool_uid, related_type=EnumMappingRelatedType.TOOL.value
        )
        for collection_id in collection_ids:
            resource.meta.batch_update_enum_mappings(
                collection_id=collection_id,
                related_type=EnumMappingRelatedType.TOOL.value,
                related_object_id=tool_uid,
                mappings=[],
            )

    def _generate_api_field_key(self, group_name, field):
        """生成 API 字段的唯一标识"""
        # 组合关键信息
        raw_str = f"{group_name}-{field.json_path}-{field.raw_name}"
        # 生成 MD5
        return get_md5(raw_str)

    def _handle_api_enum_mappings(self, tool_uid: str, config: ApiToolConfig):
        """
        处理 API 工具的枚举映射（包含嵌套的表格字段）
        """
        # 遍历分组
        for group in config.output_config.groups:
            # 遍历分组下的字段
            for field in group.output_fields:
                # 1. 处理第一层字段的枚举
                if field.enum_mappings:
                    unique_key = self._generate_api_field_key(group.name, field)
                    self.updatel_enum_mappings(
                        enum_mapping=field.enum_mappings.model_dump(),
                        tool_uid=tool_uid,
                        field_name=unique_key,
                    )

                # 2. 处理嵌套表格中的字段枚举
                field_config = field.field_config
                # 直接通过 isinstance 判断是否为表格类型配置
                if isinstance(field_config, TableFieldTypeConfig):
                    for sub_field in field_config.output_fields:
                        if sub_field.enum_mappings:
                            unique_key = self._generate_api_field_key(group.name, sub_field)
                            self.updatel_enum_mappings(
                                enum_mapping=sub_field.enum_mappings.model_dump(),
                                tool_uid=tool_uid,
                                field_name=unique_key,
                            )

    @staticmethod
    def _ensure_binding_integrity_or_raise(binding):
        try:
            assert_binding_relation_integrity(binding)
        except ValueError:
            raise drf_serializers.ValidationError({"binding": gettext_lazy("资源绑定关系不合法")})

    def filter_queryset_by_scope(self, queryset, validated_request_data: dict, username: str):
        scope_type = validated_request_data.get("scope_type")
        binding_type = validated_request_data.get("binding_type")
        if not scope_type:
            binding_filter = binding_type or BindingType.PLATFORM_BINDING
            bindings = ResourceBinding.objects.filter(
                resource_type=ResourceVisibilityType.TOOL,
                binding_type=binding_filter,
            )
            if binding_filter == BindingType.SCENE_BINDING:
                bindings = bindings.filter(binding_scenes__scene__is_deleted=False)
            tool_uids = bindings.values_list("resource_id", flat=True)
            return queryset.filter(uid__in=tool_uids)

        scope = ScopeContext(
            scope_type=scope_type,
            scope_id=validated_request_data.get("scope_id"),
        )
        scope_permission = ScopePermission(username=username)
        scene_ids = scope_permission.get_scene_ids(scope, ActionEnum.VIEW_SCENE)
        system_ids = scope_permission.get_system_ids(scope, ActionEnum.VIEW_SYSTEM)

        return CompositeScopeFilter.filter_queryset(
            queryset=queryset,
            binding_type=binding_type,
            scene_id=scene_ids,
            system_id=system_ids,
            resource_type=ResourceVisibilityType.TOOL,
            pk_field="uid",
        )

    @staticmethod
    def attach_visibility_metadata(tools: List[Tool]) -> None:
        """批量回填工具绑定可见范围，供前端按 binding/visibility 自行展示。"""
        tool_uids = [tool.uid for tool in tools]
        bindings = list(
            ResourceBinding.objects.filter(
                resource_type=ResourceVisibilityType.TOOL,
                resource_id__in=tool_uids,
            ).values("id", "resource_id", "binding_type", "visibility_type")
        )
        binding_map = {binding["resource_id"]: binding for binding in bindings}
        binding_ids = [binding["id"] for binding in bindings]
        scene_id_map = defaultdict(list)
        for binding_id, scene_id in ResourceBindingScene.objects.filter(
            binding_id__in=binding_ids,
            scene__is_deleted=False,
        ).values_list("binding_id", "scene_id"):
            scene_id_map[binding_id].append(scene_id)

        system_id_map = defaultdict(list)
        for binding_id, system_id in ResourceBindingSystem.objects.filter(binding_id__in=binding_ids).values_list(
            "binding_id", "system_id"
        ):
            system_id_map[binding_id].append(system_id)

        for tool in tools:
            binding = binding_map.get(str(tool.uid))
            visibility = {
                "binding_type": None,
                "visibility_type": None,
                "scene_ids": [],
                "system_ids": [],
            }
            if binding is not None:
                visibility = {
                    "binding_type": binding["binding_type"],
                    "visibility_type": binding["visibility_type"],
                    "scene_ids": scene_id_map[binding["id"]],
                    "system_ids": system_id_map[binding["id"]],
                }
            setattr(tool, "visibility", visibility)

    @staticmethod
    def assert_tool_can_disable(tool_uid: str) -> None:
        """校验工具是否可停用（下架），被策略字段下钻引用时禁止"""

        strategy_names = get_blocking_strategy_names(tool_uid)
        if strategy_names:
            raise ToolUsedByStrategyCannotDisable(strategy_names)

    @staticmethod
    def assert_tool_can_delete(tool_uid: str) -> None:
        """校验工具是否可删除，被策略字段下钻引用时禁止"""

        strategy_names = get_blocking_strategy_names(tool_uid)
        if strategy_names:
            raise ToolUsedByStrategyCannotDelete(strategy_names)


class _ToolExecutionContractResource(Resource):
    """历史与数据源接口共用的文档和采集约定。"""

    openapi_errors = EXECUTION_ERRORS

    tags = ["Tool"]
    support_data_collect = False
