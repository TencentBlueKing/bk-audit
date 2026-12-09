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

from typing import Annotated, Optional

from django.utils.translation import gettext_lazy
from drf_spectacular.serializers import PolymorphicProxySerializerExtension
from drf_spectacular.utils import PolymorphicProxySerializer, extend_schema_field
from pydantic import Field as PydanticField
from pydantic import ValidationError as PydanticValidationError
from rest_framework import serializers
from rest_framework.fields import DictField

from core.serializers import FlexibleListField, SortListField, SortSerializerMixin
from core.sql.model import Table as RawTable
from core.sql.parser.model import SelectField, SqlVariable
from services.web.common.caller_permission import CALLER_RESOURCE_TYPE_CHOICES
from services.web.common.constants import ScopeQueryField, ScopeType
from services.web.common.serializers import (
    OptionalScopeQuerySerializer,
    ScopeQuerySerializer,
)
from services.web.scene.constants import BindingType, PanelStatus, VisibilityScope
from services.web.scene.serializers import ResourceBindingInputSerializer
from services.web.tool.constants import (
    ApiDebugStage,
    ApiToolConfig,
    ApiToolRequestConfig,
    ApiToolTrialConfig,
    ApiVariablePosition,
    BkVisionConfig,
    DataSearchConfigTypeEnum,
    FieldCategory,
    SmartPageToolConfig,
    SQLDataSearchConfig,
    ToolDisplayPurpose,
    ToolExecutionMode,
    ToolExecutionSource,
    ToolExecutionStatus,
    ToolTypeEnum,
    api_request_origin,
    validate_poll_path_value,
)
from services.web.tool.executor.model import (
    APIToolExecuteParams,
    ApiToolExecuteResult,
    BkVisionExecuteResult,
    DataSearchToolExecuteParams,
    DataSearchToolExecuteResult,
    SmartPageExecuteParams,
    SmartPageExecuteResult,
    ToolVariable,
)
from services.web.tool.models import Tool


class ListToolTagsResponseSerializer(serializers.Serializer):
    """
    List Tool Tags
    """

    tag_id = serializers.CharField(label=gettext_lazy("Tag ID"))
    tag_name = serializers.CharField(label=gettext_lazy("Tag Name"))
    tool_count = serializers.IntegerField(label=gettext_lazy("Tool Count"), required=False)


class ToolContractVariants(PolymorphicProxySerializer):
    """部分旧结果与扩展结果字段重合，文档接受任一可用形状。"""


class ToolContractVariantsExtension(PolymorphicProxySerializerExtension):
    target_class = ToolContractVariants

    def map_serializer(self, auto_schema, direction):
        return {"anyOf": super().map_serializer(auto_schema, direction)["oneOf"]}


# 针对 config 字段的多态 Schema 定义
@extend_schema_field(
    ToolContractVariants(
        component_name='ToolConfigPoly',
        serializers=[SQLDataSearchConfig, ApiToolConfig, BkVisionConfig, SmartPageToolConfig],
        resource_type_field_name=None,
    )
)
class ToolConfigField(serializers.DictField):
    """
    自定义字段，用于支持多态文档生成
    """

    pass


def validate_api_tool_config(config):
    """在 Web 配置入口报告字段位置，不在报错中回显配置值。"""
    try:
        return ApiToolConfig.model_validate(config).model_dump(mode="json")
    except PydanticValidationError as exc:
        raise serializers.ValidationError(
            {
                "config": {
                    ".".join(map(str, error["loc"])) or "output_config": error["msg"]
                    for error in exc.errors(include_input=False, include_context=False, include_url=False)
                }
            }
        ) from exc


def validate_latest_tool_name_unique(name: str, exclude_uid: Optional[str] = None) -> None:
    queryset = Tool.all_latest_tools().filter(name=name)
    if exclude_uid:
        queryset = queryset.exclude(uid=exclude_uid)
    if queryset.exists():
        raise serializers.ValidationError({"name": gettext_lazy("工具名称已存在")})


# 针对 params 字段的多态 Schema 定义
@extend_schema_field(
    ToolContractVariants(
        component_name='ToolParamsPoly',
        serializers=[
            APIToolExecuteParams,
            DataSearchToolExecuteParams,
            SmartPageExecuteParams,
        ],
        resource_type_field_name=None,
    )
)
class ToolParamsField(serializers.DictField):
    """
    自定义字段，用于支持多态文档生成
    """


@extend_schema_field(
    PolymorphicProxySerializer(
        component_name='ToolResultPoly',
        serializers=[
            DataSearchToolExecuteResult,
            ApiToolExecuteResult,
            BkVisionExecuteResult,
            SmartPageExecuteResult,
        ],
        resource_type_field_name=None,
    )
)
class ToolResultField(serializers.DictField):
    """
    自定义字段，用于支持多态执行结果文档
    """

    pass


class ToolCreateRequestSerializer(serializers.Serializer):
    tool_type = serializers.ChoiceField(choices=ToolTypeEnum.choices, label=gettext_lazy("工具类型"))
    display_purpose = serializers.ChoiceField(
        choices=ToolDisplayPurpose.choices, default=ToolDisplayPurpose.QUERY, label=gettext_lazy("展示用途")
    )
    config = ToolConfigField(label=gettext_lazy("工具配置"), help_text=gettext_lazy("根据工具类型，配置结构不同"))
    name = serializers.CharField(label=gettext_lazy("工具名称"))
    description = serializers.CharField(required=False, allow_blank=True, label=gettext_lazy("工具描述"))
    namespace = serializers.CharField(label=gettext_lazy("命名空间"), required=False, default="default")
    version = serializers.IntegerField(default=1, label=gettext_lazy("版本"))
    # 与需求"创建页工具广场展示默认开启"对齐：API 创建默认上广场；模型层默认仍 unpublished（内部直接建库场景）
    status = serializers.ChoiceField(choices=PanelStatus.choices, required=False, default=PanelStatus.PUBLISHED)
    tags = serializers.ListField(
        child=serializers.CharField(), required=False, allow_empty=True, label=gettext_lazy("标签列表"), default=[]
    )
    data_search_config_type = serializers.ChoiceField(
        choices=DataSearchConfigTypeEnum.choices,
        required=False,
        label=gettext_lazy("数据查询配置类型"),
        help_text=gettext_lazy("仅在 tool_type=data_search 时必须，支持 simple/sql"),
    )
    updated_time = serializers.DateTimeField(required=False, label="更新时间", format="%Y-%m-%d %H:%M:%S", allow_null=True)

    def validate(self, attrs):
        attrs = super().validate(attrs)
        tool_type = attrs["tool_type"]
        config = attrs["config"]
        if tool_type == ToolTypeEnum.DATA_SEARCH and "data_search_config_type" not in attrs:
            raise serializers.ValidationError({"data_search_config_type": gettext_lazy("数据查询配置类型不能为空")})
        if tool_type == ToolTypeEnum.SMART_PAGE:
            raise serializers.ValidationError({"tool_type": gettext_lazy("当前暂不支持智能页面工具创建")})

        if tool_type == ToolTypeEnum.BK_VISION:
            validated_config = BkVisionConfig.model_validate(config).model_dump()
        elif tool_type == ToolTypeEnum.DATA_SEARCH:
            validated_config = SQLDataSearchConfig.model_validate(config).model_dump()
        elif tool_type == ToolTypeEnum.API:
            validated_config = validate_api_tool_config(config)
        else:
            raise serializers.ValidationError({"tool_type": f"不支持的工具类型: {tool_type}"})
        attrs["config"] = validated_config
        validate_latest_tool_name_unique(attrs["name"])
        return attrs


class ToolUpdateRequestSerializer(serializers.Serializer):
    uid = serializers.CharField(label=gettext_lazy("工具 UID"))
    display_purpose = serializers.ChoiceField(
        choices=ToolDisplayPurpose.choices, required=False, label=gettext_lazy("展示用途")
    )
    config = ToolConfigField(required=False, label=gettext_lazy("工具配置"), help_text=gettext_lazy("根据工具类型，配置结构不同"))
    name = serializers.CharField(required=False, label=gettext_lazy("工具名称"))
    namespace = serializers.CharField(required=False, label=gettext_lazy("命名空间"))
    description = serializers.CharField(required=False, allow_blank=True, label=gettext_lazy("工具描述"))
    status = serializers.ChoiceField(choices=PanelStatus.choices, required=False, label=gettext_lazy("上架状态"))
    # tags 可选：不传时保持现有标签（部分更新语义，由 UpdateTool 回填）
    tags = serializers.ListField(
        child=serializers.CharField(), required=False, allow_empty=True, label=gettext_lazy("标签列表")
    )
    updated_time = serializers.DateTimeField(required=False, label="更新时间", format="%Y-%m-%d %H:%M:%S", allow_null=True)

    def validate(self, attrs):
        attrs = super().validate(attrs)
        uid = attrs["uid"]
        config = attrs.get("config")

        tool = Tool.last_version_tool(uid)
        tool_type = tool.tool_type

        if config:
            if tool_type == ToolTypeEnum.BK_VISION:
                validated_config = BkVisionConfig.model_validate(config).model_dump()
            elif tool_type == ToolTypeEnum.DATA_SEARCH:
                validated_config = SQLDataSearchConfig.model_validate(config).model_dump()
            elif tool_type == ToolTypeEnum.API:
                validated_config = validate_api_tool_config(config)
            elif tool_type == ToolTypeEnum.SMART_PAGE:
                # smart_page 仅提取 default_value_overrides 和 usage_limits，忽略 data_sources 等敏感字段
                validated_config = SmartPageToolConfig.model_validate(config)
                attrs["_smart_page_overrides"] = validated_config.default_value_overrides.model_dump()
                attrs["_smart_page_usage_limits"] = validated_config.usage_limits.model_dump()
                # 允许编辑基础信息和覆盖配置，避免越权改写其他字段
                allowed_keys = {
                    "uid",
                    "name",
                    "description",
                    "display_purpose",
                    "namespace",
                    "status",
                    "tags",
                    "_smart_page_overrides",
                    "_smart_page_usage_limits",
                    "visibility",
                    "scene_id",
                    "updated_time",
                }
                for key in [k for k in list(attrs.keys()) if k not in allowed_keys]:
                    attrs.pop(key)
            else:
                raise serializers.ValidationError({"uid": f"不支持的工具类型: {tool_type}"})
            # smart_page 分支已 pop config，此处仅对其他工具类型回写校验后的 config
            if "config" in attrs:
                attrs["config"] = validated_config
        if "name" in attrs:
            validate_latest_tool_name_unique(attrs["name"], exclude_uid=uid)
        return attrs


class ToolResponseSerializer(serializers.Serializer):
    uid = serializers.CharField(label=gettext_lazy("工具 UID"))
    version = serializers.IntegerField(label=gettext_lazy("工具版本"))


class ToolPublishResponseSerializer(serializers.ModelSerializer):
    class Meta:
        model = Tool
        fields = ["uid", "name", "status"]


class ToolRetrieveRequestSerializer(serializers.Serializer):
    uid = serializers.CharField(label=gettext_lazy("工具 UID"))
    # 场景隔离相关字段（场景级工具删除时使用）
    scene_id = serializers.IntegerField(required=False, allow_null=True, label=gettext_lazy("所属场景ID"))
    system_id = serializers.CharField(required=False, allow_null=True, allow_blank=True, label=gettext_lazy("所属系统ID"))


class PlatformSceneToolCreateRequestSerializer(ToolCreateRequestSerializer, OptionalScopeQuerySerializer):
    """平台级工具创建请求。顶层 scope 用于采纳调试样例。"""

    visibility = ResourceBindingInputSerializer(required=False)


class PlatformSceneToolUpdateRequestSerializer(ToolUpdateRequestSerializer, OptionalScopeQuerySerializer):
    """平台级工具更新请求。顶层 scope 用于采纳调试样例。"""

    visibility = ResourceBindingInputSerializer(required=False)


class SceneScopeToolCreateRequestSerializer(ToolCreateRequestSerializer):
    """场景级工具创建请求（scene_id 必填）"""

    scene_id = serializers.IntegerField(required=True, label=gettext_lazy("所属场景ID"))


class SceneScopeToolUpdateRequestSerializer(ToolUpdateRequestSerializer):
    """场景级工具更新请求（scene_id 必填）"""

    scene_id = serializers.IntegerField(required=True, label=gettext_lazy("所属场景ID"))


class SceneScopeToolDeleteRequestSerializer(ToolRetrieveRequestSerializer):
    """场景级工具删除请求（scene_id 必填）"""

    scene_id = serializers.IntegerField(required=True, label=gettext_lazy("所属场景ID"))


class PlatformSceneToolPublishRequestSerializer(serializers.Serializer):
    """平台级工具上架/下架请求"""

    uid = serializers.CharField(label=gettext_lazy("工具 UID"))
    status = serializers.ChoiceField(choices=PanelStatus.choices, required=False, label=gettext_lazy("上架状态"))


class SceneScopeToolPublishRequestSerializer(serializers.Serializer):
    """场景级工具上架/下架请求（scene_id 必填）"""

    uid = serializers.CharField(label=gettext_lazy("工具 UID"))
    scene_id = serializers.IntegerField(required=True, label=gettext_lazy("所属场景ID"))
    status = serializers.ChoiceField(choices=PanelStatus.choices, required=False, label=gettext_lazy("上架状态"))


class ToolStrategyRefSerializer(serializers.Serializer):
    """引用工具且会阻塞停用/删除的策略"""

    strategy_id = serializers.IntegerField(label=gettext_lazy("策略ID"))
    strategy_name = serializers.CharField(label=gettext_lazy("策略名称"))


class ToolMetadataResponseSerializer(serializers.ModelSerializer):
    display_purpose = serializers.ChoiceField(
        choices=ToolDisplayPurpose.choices,
        default=ToolDisplayPurpose.QUERY,
        label=gettext_lazy("展示用途"),
    )

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if isinstance(instance, Tool):
            # 列表 Resource 还会用本序列化器校验字典，保留对外字段名。
            data["display_purpose"] = instance.effective_display_purpose
        return data


class ToolListAllResponseSerializer(ToolMetadataResponseSerializer):
    tags = serializers.ListField(child=serializers.CharField(), label=gettext_lazy("标签列表"))
    strategies = serializers.ListField(child=serializers.IntegerField(), label="关联策略")
    strategy_refs = ToolStrategyRefSerializer(many=True, required=False, default=list, label=gettext_lazy("引用策略"))
    can_disable = serializers.BooleanField(required=False, default=True, label=gettext_lazy("是否可停用"))
    can_delete = serializers.BooleanField(required=False, default=True, label=gettext_lazy("是否可删除"))
    favorite = serializers.BooleanField(required=False, default=False, label=gettext_lazy("是否收藏"))
    binding_type = serializers.ChoiceField(
        choices=BindingType.choices,
        required=False,
        allow_null=True,
        label=gettext_lazy("绑定类型"),
        help_text=gettext_lazy("资源绑定类型：platform_binding 表示平台级绑定，scene_binding 表示场景级绑定"),
    )

    class Meta:
        model = Tool
        validators = []
        fields = [
            "uid",
            "name",
            "description",
            "tool_type",
            "display_purpose",
            "created_by",
            "updated_by",
            "version",
            "namespace",
            "status",
            "tags",
            "strategies",
            "strategy_refs",
            "can_disable",
            "can_delete",
            "favorite",
            "binding_type",
        ]


class ToolVisibilitySerializer(serializers.Serializer):
    """工具绑定可见范围。"""

    binding_type = serializers.ChoiceField(
        choices=BindingType.choices,
        required=False,
        allow_null=True,
        label=gettext_lazy("绑定类型"),
    )
    visibility_type = serializers.ChoiceField(
        choices=VisibilityScope.choices,
        required=False,
        allow_null=True,
        label=gettext_lazy("可见范围类型"),
    )
    scene_ids = serializers.ListField(
        child=serializers.IntegerField(),
        required=False,
        label=gettext_lazy("场景ID列表"),
    )
    system_ids = serializers.ListField(
        child=serializers.CharField(),
        required=False,
        label=gettext_lazy("系统ID列表"),
    )


class ToolSerializer(serializers.ModelSerializer):
    """供 IAM 资源供应商读取已有属性。"""

    class Meta:
        model = Tool
        exclude = ["display_purpose"]


class ToolListResponseSerializer(ToolMetadataResponseSerializer):
    tags = serializers.ListField(child=serializers.CharField(), label=gettext_lazy("标签列表"))
    permission = serializers.DictField(required=False, label=gettext_lazy("权限信息"))
    strategies = serializers.ListField(child=serializers.IntegerField(), label="关联策略")
    strategy_refs = ToolStrategyRefSerializer(many=True, required=False, default=list, label=gettext_lazy("引用策略"))
    can_disable = serializers.BooleanField(required=False, default=True, label=gettext_lazy("是否可停用"))
    can_delete = serializers.BooleanField(required=False, default=True, label=gettext_lazy("是否可删除"))
    favorite = serializers.BooleanField(required=False, default=False, label=gettext_lazy("是否收藏"))
    visibility = ToolVisibilitySerializer(required=False, label=gettext_lazy("可见范围"))
    binding_type = serializers.ChoiceField(
        choices=BindingType.choices,
        required=False,
        allow_null=True,
        label=gettext_lazy("绑定类型"),
        help_text=gettext_lazy("资源绑定类型：platform_binding 表示平台级绑定，scene_binding 表示场景级绑定"),
    )

    class Meta:
        model = Tool
        validators = []
        fields = [
            "uid",
            "name",
            "tool_type",
            "display_purpose",
            "version",
            "description",
            "namespace",
            "updated_by",
            "updated_at",
            "created_by",
            "created_at",
            "tags",
            "permission",
            "strategies",
            "strategy_refs",
            "can_disable",
            "can_delete",
            "is_bkvision",
            "favorite",
            "status",
            "visibility",
            "binding_type",
        ]


class ToolRetrieveResponseSerializer(ToolMetadataResponseSerializer):
    strategies = serializers.ListField(child=serializers.IntegerField(), label="关联策略")
    strategy_refs = ToolStrategyRefSerializer(many=True, required=False, default=list, label=gettext_lazy("引用策略"))
    can_disable = serializers.BooleanField(required=False, default=True, label=gettext_lazy("是否可停用"))
    can_delete = serializers.BooleanField(required=False, default=True, label=gettext_lazy("是否可删除"))
    tags = serializers.ListField(child=serializers.CharField(), label=gettext_lazy("标签列表"))
    config = ToolConfigField(label=gettext_lazy("工具配置"), help_text=gettext_lazy("根据工具类型，配置结构不同"))
    data_search_config_type = serializers.SerializerMethodField()
    permission_owner = serializers.SerializerMethodField()
    favorite = serializers.BooleanField(required=False, default=False, label=gettext_lazy("是否收藏"))
    allowed_account_types = serializers.ListField(
        child=serializers.CharField(),
        required=False,
        label=gettext_lazy("允许的账号类型"),
        help_text=gettext_lazy("根据场景/系统ID计算出的允许账号类型列表"),
    )

    def get_data_search_config_type(self, obj):
        if hasattr(obj, "data_search_config") and obj.data_search_config:
            return obj.data_search_config.data_search_config_type
        return None

    def get_permission_owner(self, obj: Tool):
        return obj.get_permission_owner()

    class Meta:
        model = Tool
        fields = [
            "uid",
            "name",
            "tool_type",
            "display_purpose",
            "version",
            "description",
            "namespace",
            "created_by",
            "created_at",
            "updated_by",
            "updated_at",
            "strategies",
            "strategy_refs",
            "can_disable",
            "can_delete",
            "config",
            "tags",
            "data_search_config_type",
            "permission_owner",
            "is_bkvision",
            "favorite",
            "status",
            "allowed_account_types",
        ]


class ScopeBindingRequestSerializer(ScopeQuerySerializer):
    binding_type = serializers.ChoiceField(
        choices=BindingType.choices,
        required=False,
        allow_null=True,
        default=None,
        label=gettext_lazy("绑定类型"),
        help_text="可选：platform_binding=平台级，scene_binding=场景级；不传时按接口默认行为",
    )

    def validate(self, attrs: dict) -> dict:
        attrs = super().validate(attrs)
        scope_type = attrs.get(ScopeQueryField.SCOPE_TYPE)
        binding_type = attrs.get("binding_type")

        if scope_type in {ScopeType.CROSS_SYSTEM, ScopeType.SYSTEM} and binding_type == BindingType.SCENE_BINDING:
            raise serializers.ValidationError(
                {"binding_type": "系统视角 scope 不支持 binding_type=scene_binding，请使用 platform_binding 或不传。"}
            )

        return attrs


class ListToolTagsRequestSerializer(ScopeBindingRequestSerializer):
    status = serializers.ChoiceField(
        choices=PanelStatus.choices,
        required=False,
        allow_null=True,
        default=None,
        label=gettext_lazy("上架状态"),
    )


class ListToolAllRequestSerializer(ScopeBindingRequestSerializer):
    status = serializers.ChoiceField(
        choices=PanelStatus.choices,
        required=False,
        allow_null=True,
        default=None,
        label=gettext_lazy("上架状态"),
    )
    name = FlexibleListField(child=serializers.CharField(allow_blank=False), required=False, label="工具名称")
    description = FlexibleListField(child=serializers.CharField(allow_blank=True), required=False, label="工具说明")
    tool_type = FlexibleListField(
        child=serializers.ChoiceField(choices=ToolTypeEnum.choices),
        required=False,
        label=gettext_lazy("工具类型"),
    )
    created_by = FlexibleListField(child=serializers.CharField(allow_blank=False), required=False, label="创建人")
    updated_by = FlexibleListField(child=serializers.CharField(allow_blank=False), required=False, label="更新人")


class OptionalScopeBindingRequestSerializer(ScopeBindingRequestSerializer):
    """工具列表可选 scope 参数。"""

    scope_type = serializers.ChoiceField(choices=ScopeType.choices, required=False, allow_null=True)
    scope_id = serializers.CharField(required=False, allow_blank=True, allow_null=True)

    def validate(self, attrs: dict) -> dict:
        scope_type = attrs.get(ScopeQueryField.SCOPE_TYPE)
        scope_id = attrs.get(ScopeQueryField.SCOPE_ID)

        if not scope_type:
            if scope_id:
                raise serializers.ValidationError({ScopeQueryField.SCOPE_TYPE: "传入 scope_id 时必须同时传入 scope_type。"})
            attrs.pop(ScopeQueryField.SCOPE_TYPE, None)
            attrs.pop(ScopeQueryField.SCOPE_ID, None)
            return attrs

        return super().validate(attrs)


TOOL_LIST_SORT_FIELDS = ["favorite", "name", "updated_at", "created_at"]
TOOL_LIST_SORT_FIELD_DESCRIPTIONS = {
    "favorite": gettext_lazy("是否收藏"),
    "name": gettext_lazy("工具名称"),
    "updated_at": gettext_lazy("更新时间"),
    "created_at": gettext_lazy("创建时间"),
}


class ListRequestSerializer(SortSerializerMixin, OptionalScopeBindingRequestSerializer):
    visibility_type = serializers.ChoiceField(
        choices=VisibilityScope.choices,
        required=False,
        allow_null=True,
        label=gettext_lazy("可见范围类型"),
    )
    scene_ids = FlexibleListField(child=serializers.IntegerField(), required=False, label=gettext_lazy("场景ID列表"))
    system_ids = FlexibleListField(child=serializers.CharField(), required=False, label=gettext_lazy("系统ID列表"))
    keyword = serializers.CharField(required=False, allow_blank=True, label="搜索关键字")
    tags = serializers.ListField(
        child=serializers.IntegerField(), required=False, allow_empty=True, label="标签ID列表", default=[]
    )
    my_created = serializers.BooleanField(required=False, default=False, label="是否筛选我创建的")
    recent_used = serializers.BooleanField(required=False, default=False, label="是否筛选最近使用")
    status = FlexibleListField(
        child=serializers.ChoiceField(choices=PanelStatus.choices),
        required=False,
        label=gettext_lazy("上架状态"),
    )
    name = FlexibleListField(child=serializers.CharField(allow_blank=False), required=False, label="工具名称")
    description = FlexibleListField(child=serializers.CharField(allow_blank=True), required=False, label="工具说明")
    tool_type = FlexibleListField(
        child=serializers.ChoiceField(choices=ToolTypeEnum.choices),
        required=False,
        label=gettext_lazy("工具类型"),
    )
    updated_by = FlexibleListField(child=serializers.CharField(allow_blank=False), required=False, label="更新人")
    sort = SortListField(
        allowed_fields=TOOL_LIST_SORT_FIELDS,
        field_descriptions=TOOL_LIST_SORT_FIELD_DESCRIPTIONS,
    )


class SqlAnalyseRequestSerializer(serializers.Serializer):
    """SQL 分析请求参数"""

    sql = serializers.CharField(label=gettext_lazy("SQL"))
    dialect = serializers.CharField(required=False, allow_blank=True, allow_null=True, default='hive')
    with_permission = serializers.BooleanField(required=False, default=False)
    scene_id = serializers.IntegerField(label=gettext_lazy("场景ID"), required=False, allow_null=True)


class SqlAnalyseWithToolRequestSerializer(SqlAnalyseRequestSerializer):
    """SQL 分析(带工具)请求参数"""

    uid = serializers.CharField(label=gettext_lazy("工具 UID"))


class Table(RawTable):
    """
    带业务逻辑的表
    """

    permission: Annotated[Optional[dict], DictField(allow_empty=True, allow_null=True, default=dict)] = PydanticField(
        default_factory=dict, description="权限信息"
    )


class SqlAnalyseResponseSerializer(serializers.Serializer):
    referenced_tables = Table.drf_serializer(many=True)
    sql_variables = SqlVariable.drf_serializer(many=True)
    result_fields = SelectField.drf_serializer(many=True)
    original_sql = serializers.CharField()
    dialect = serializers.CharField(allow_null=True, required=False)


class ExecuteToolReqSerializer(serializers.Serializer):
    uid = serializers.CharField()
    params = ToolParamsField(label=gettext_lazy("工具执行参数"))
    caller_resource_type = serializers.ChoiceField(required=False, choices=CALLER_RESOURCE_TYPE_CHOICES)
    caller_resource_id = serializers.CharField(required=False, allow_blank=True)
    drill_field = serializers.CharField(required=False, allow_blank=True)
    event_start_time = serializers.CharField(required=False, allow_blank=True)
    event_end_time = serializers.CharField(required=False, allow_blank=True)


class _ExplicitBooleanField(serializers.BooleanField):
    """表单和 JSON 一致保留布尔字段的缺省状态。"""

    default_empty_html = serializers.empty


class WebExecuteToolRequestSerializer(ExecuteToolReqSerializer, OptionalScopeQuerySerializer):
    namespace = serializers.CharField(required=False, max_length=255)
    record_history = _ExplicitBooleanField(required=False, help_text=gettext_lazy("广场主动查询为 true，分页为 false，省略兼容原调用。"))


class ExecuteToolRespSerializer(serializers.Serializer):
    data = ToolResultField(label=gettext_lazy("执行结果"))
    tool_type = serializers.ChoiceField(choices=ToolTypeEnum.choices)


class ToolFileMetadataSerializer(serializers.Serializer):
    filename = serializers.CharField()
    content_type = serializers.CharField()
    size_bytes = serializers.IntegerField(min_value=0)


class ToolAttachmentMetadataSerializer(ToolFileMetadataSerializer):
    attachment_id = serializers.UUIDField()
    previewable = serializers.BooleanField()


class ToolSyncExecutionResultSerializer(serializers.Serializer):
    execution_id = serializers.UUIDField()
    status_code = serializers.IntegerField(min_value=100, max_value=599)
    result = serializers.JSONField(required=False, allow_null=True)
    attachments = ToolAttachmentMetadataSerializer(many=True)


class ToolAsyncExecutionResultSerializer(serializers.Serializer):
    response_mode = serializers.ChoiceField(choices=[ToolExecutionMode.ASYNC])
    execution_id = serializers.UUIDField()
    status = serializers.ChoiceField(choices=ToolExecutionStatus.choices)
    message = serializers.CharField(allow_blank=True, help_text=gettext_lazy("即时失败说明。提交中或处理中为空。"))


class ToolApiTrialResultSerializer(serializers.Serializer):
    debug_stage = serializers.ChoiceField(choices=[ApiDebugStage.SUBMIT, ApiDebugStage.POLL])
    http_status = serializers.IntegerField(min_value=100, max_value=599)
    result = serializers.JSONField(allow_null=True)
    attachments = ToolFileMetadataSerializer(many=True)


@extend_schema_field(
    ToolContractVariants(
        component_name="WebToolResult",
        serializers=[
            DataSearchToolExecuteResult,
            ApiToolExecuteResult,
            BkVisionExecuteResult,
            SmartPageExecuteResult,
            ToolSyncExecutionResultSerializer,
            ToolAsyncExecutionResultSerializer,
        ],
        resource_type_field_name=None,
    )
)
class WebToolResultField(ToolResultField):
    """旧结果保持原样，校验带执行标识的新结果。"""

    def to_internal_value(self, data):
        result = super().to_internal_value(data)
        if result.get("response_mode") == ToolExecutionMode.ASYNC:
            serializer = ToolAsyncExecutionResultSerializer(data=result)
        elif "execution_id" in result:
            serializer = ToolSyncExecutionResultSerializer(data=result)
        else:
            return result
        serializer.is_valid(raise_exception=True)
        return serializer.data


@extend_schema_field(
    ToolContractVariants(
        component_name="ToolDebugResult",
        serializers=[
            DataSearchToolExecuteResult,
            ApiToolExecuteResult,
            ToolSyncExecutionResultSerializer,
            ToolAsyncExecutionResultSerializer,
            ToolApiTrialResultSerializer,
        ],
        resource_type_field_name=None,
    )
)
class ToolDebugResultField(WebToolResultField):
    def to_internal_value(self, data):
        if isinstance(data, dict) and "debug_stage" in data:
            serializer = ToolApiTrialResultSerializer(data=data)
            serializer.is_valid(raise_exception=True)
            return serializer.data
        return super().to_internal_value(data)


class WebExecuteToolResponseSerializer(ExecuteToolRespSerializer):
    data = WebToolResultField()


class ToolExecuteDebugResponseSerializer(ExecuteToolRespSerializer):
    data = ToolDebugResultField()


class UserQueryTableAuthCheckReqSerializer(serializers.Serializer):
    tables = serializers.ListField(label=gettext_lazy("表名列表"), child=serializers.CharField())
    username = serializers.CharField(
        label=gettext_lazy("用户名"),
        required=False,
        allow_blank=True,
        help_text="默认使用当前登录用户，也可指定其他用户",
    )


class UserQueryTableAuthCheckRespSerializer(serializers.Serializer):
    has_auth = serializers.BooleanField()


class ApiToolPollTrialParamSerializer(serializers.Serializer):
    position = serializers.ChoiceField(choices=ApiVariablePosition.choices)
    name = serializers.CharField(min_length=1)
    value = serializers.JSONField(help_text=gettext_lazy("非 null 的 JSON 值。路径参数只接受非空字符串或整数，且不能为 . 或 ..。"))

    def validate(self, attrs):
        if attrs["position"] == ApiVariablePosition.PATH:
            try:
                validate_poll_path_value(attrs["value"])
            except ValueError as error:
                raise serializers.ValidationError({"value": str(error)}) from None
        return attrs


class ApiToolDebugParamsSerializer(serializers.Serializer):
    tool_variables = ToolVariable.drf_serializer(many=True, required=False)
    debug_stage = serializers.ChoiceField(choices=ApiDebugStage.choices, default=ApiDebugStage.FULL)
    poll_params = ApiToolPollTrialParamSerializer(
        many=True, required=False, help_text=gettext_lazy("仅 poll 阶段使用。每个位置和参数名须恰好提供一个本次试调值。")
    )


@extend_schema_field(
    ToolContractVariants(
        component_name="ToolDebugParams",
        serializers=[ApiToolDebugParamsSerializer, DataSearchToolExecuteParams],
        resource_type_field_name=None,
    )
)
class ToolDebugParamsField(serializers.DictField):
    pass


@extend_schema_field(
    ToolContractVariants(
        component_name="ToolDebugConfig",
        serializers=[ApiToolConfig, ApiToolTrialConfig, SQLDataSearchConfig],
        resource_type_field_name=None,
    )
)
class ToolDebugConfigField(serializers.DictField):
    pass


class ToolExecuteDebugSerializer(OptionalScopeQuerySerializer):
    namespace = serializers.CharField(required=False, max_length=255)
    uid = serializers.CharField(required=False, max_length=64, label=gettext_lazy("编辑中的工具 UID"))
    tool_type = serializers.ChoiceField(choices=ToolTypeEnum.choices, label=gettext_lazy("工具类型"))
    config = ToolDebugConfigField(
        label=gettext_lazy("工具配置"),
        help_text=gettext_lazy("full 使用完整工具配置，submit 和 poll 使用试调草稿。"),
    )
    params = ToolDebugParamsField(
        label=gettext_lazy("调试执行参数"),
        required=False,
        default=dict,
        help_text=gettext_lazy("与正式执行时一致的工具入参"),
    )

    def validate(self, attrs):
        attrs = super().validate(attrs)
        if attrs["tool_type"] != ToolTypeEnum.API:
            return attrs
        params = attrs["params"]
        if "debug_stage" in params:
            attrs["_explicit_debug_stage"] = True
        trial_params = ApiToolDebugParamsSerializer(data=params)
        trial_params.is_valid(raise_exception=True)
        stage = params["debug_stage"] = trial_params.validated_data["debug_stage"]
        if stage != ApiDebugStage.POLL and "poll_params" in params:
            raise serializers.ValidationError({"params": "poll_params 仅在轮询试调使用。"})
        if stage == ApiDebugStage.FULL:
            validate_api_tool_config(attrs["config"])
            return attrs

        config = attrs["config"]
        try:
            if stage == ApiDebugStage.SUBMIT:
                ApiToolRequestConfig.model_validate(config)
            else:
                poll_params = trial_params.validated_data.get("poll_params")
                self._validate_poll_trial(config, poll_params)
                params["poll_params"] = poll_params
        except ValueError as exc:
            raise serializers.ValidationError({"config": "提交或轮询试调配置无效。"}) from exc
        return attrs

    @staticmethod
    def _validate_poll_trial(config, poll_params):
        trial = ApiToolTrialConfig.model_validate(config)
        polling = trial.output_config.polling if trial.output_config else None
        if not polling or not polling.poll_request:
            raise ValueError("轮询试调必须指定请求地址和参数。")
        poll_request = polling.poll_request
        if api_request_origin(trial.api_config.url) != api_request_origin(poll_request.url):
            raise ValueError("轮询 URL 必须与提交 URL 同源。")
        expected_params = {(param.position, param.name) for param in poll_request.parameters}
        provided = [(item["position"], item["name"]) for item in poll_params or ()]
        if poll_params is None or len(provided) != len(set(provided)) or set(provided) != expected_params:
            raise serializers.ValidationError({"params": "请为每个轮询参数的位置和名称填写且仅填写一个本次试调值。"})


class ToolExecutionListRequestSerializer(OptionalScopeQuerySerializer):
    namespace = serializers.CharField(max_length=255)
    source = serializers.ChoiceField(choices=ToolExecutionSource.choices, required=False)
    tool_uid = serializers.CharField(max_length=64, required=False)
    execution_mode = serializers.ChoiceField(choices=ToolExecutionMode.choices, required=False)
    scope_type = serializers.ChoiceField(
        choices=[*ScopeType.choices, ("", gettext_lazy("无范围"))],
        required=False,
        allow_blank=True,
        help_text=gettext_lazy("省略表示不按范围过滤。空字符串表示无范围的调试记录。"),
    )

    def validate(self, attrs):
        if attrs.get("scope_type") == "":
            if attrs.get("scope_id"):
                raise serializers.ValidationError({"scope_id": "无范围记录没有 scope_id。"})
            attrs["scope_id"] = ""
            return attrs
        attrs = super().validate(attrs)
        if attrs.get("scope_type") in (ScopeType.CROSS_SCENE, ScopeType.CROSS_SYSTEM):
            attrs["scope_id"] = ""
        return attrs


class ToolExecutionDetailRequestSerializer(serializers.Serializer):
    namespace = serializers.CharField(max_length=255)
    execution_id = serializers.UUIDField()


class ToolExecutionInputSummarySerializer(serializers.Serializer):
    raw_name = serializers.CharField()
    display_name = serializers.CharField()
    hidden = serializers.BooleanField()
    refillable = serializers.BooleanField()
    value = serializers.JSONField(required=False, allow_null=True)

    @staticmethod
    def _hide_value(data):
        if data["hidden"]:
            data.pop("value", None)
            data["refillable"] = False
        return data

    def validate(self, attrs):
        return self._hide_value(attrs)

    def to_representation(self, instance):
        return self._hide_value(super().to_representation(instance))


class ToolExecutionListItemSerializer(serializers.Serializer):
    execution_id = serializers.UUIDField()
    source = serializers.ChoiceField(choices=ToolExecutionSource.choices)
    tool_uid = serializers.CharField(max_length=64, allow_blank=True)
    scope_type = serializers.ChoiceField(choices=[*ScopeType.choices, ("", gettext_lazy("无范围"))], allow_blank=True)
    scope_id = serializers.CharField(allow_blank=True)
    execution_mode = serializers.ChoiceField(choices=ToolExecutionMode.choices)
    status = serializers.ChoiceField(choices=ToolExecutionStatus.choices)
    submitted_at = serializers.DateTimeField(format="iso-8601")
    duration_ms = serializers.IntegerField(min_value=0)
    input_summary = ToolExecutionInputSummarySerializer(many=True)


class ToolExecutionDetailResponseSerializer(ToolExecutionListItemSerializer):
    updated_at = serializers.DateTimeField(format="iso-8601")
    finished_at = serializers.DateTimeField(format="iso-8601", allow_null=True)
    message = serializers.CharField(allow_blank=True)
    result = serializers.JSONField(allow_null=True)
    attachments = ToolAttachmentMetadataSerializer(many=True)


class ToolExecutionAttachmentRequestSerializer(serializers.Serializer):
    namespace = serializers.CharField(max_length=255)
    attachment_id = serializers.UUIDField()
    disposition = serializers.ChoiceField(choices=["inline", "attachment"], default="attachment")


class ToolDataSourceListRequestSerializer(OptionalScopeQuerySerializer):
    namespace = serializers.CharField(max_length=255)


class ToolDataSourceParameterOriginSerializer(serializers.Serializer):
    kind = serializers.ChoiceField(choices=["builtin", "platform"])
    field_category = serializers.ChoiceField(choices=FieldCategory.choices, required=False)
    multiple = serializers.BooleanField(required=False)
    uid = serializers.UUIDField(required=False)

    def validate(self, attrs):
        if attrs["kind"] == "builtin":
            if not attrs.get("field_category") or "uid" in attrs:
                raise serializers.ValidationError("内置来源需要内置字段类型。")
        elif "uid" not in attrs or "field_category" in attrs or "multiple" in attrs:
            raise serializers.ValidationError("平台来源需要平台数据源 UID。")
        return attrs


class ToolDataSourceSplitSerializer(serializers.Serializer):
    start_field = serializers.CharField()
    end_field = serializers.CharField()

    def validate(self, attrs):
        if attrs["start_field"] == attrs["end_field"]:
            raise serializers.ValidationError("起止参数名必须不同。")
        return attrs


class ToolDataSourceParameterListSerializer(serializers.ListSerializer):
    def validate(self, data):
        names = [item["name"] for item in data]
        if len(names) != len(set(names)):
            raise serializers.ValidationError("数据源参数名必须唯一。")
        bind_names = []
        for item in data:
            if split := item.get("split_config"):
                bind_names.extend((split["start_field"], split["end_field"]))
            else:
                bind_names.append(item["name"])
        if len(bind_names) != len(set(bind_names)):
            raise serializers.ValidationError("时间区间拆分后用于 SQL 绑定的参数名必须唯一。")
        return data


class ToolDataSourceParameterSerializer(serializers.Serializer):
    name = serializers.CharField()
    value_type = serializers.ChoiceField(choices=["string", "string_list", "time_range"])
    required = serializers.BooleanField()
    source = ToolDataSourceParameterOriginSerializer()
    split_config = ToolDataSourceSplitSerializer(required=False)

    class Meta:
        list_serializer_class = ToolDataSourceParameterListSerializer

    def validate(self, attrs):
        source = attrs["source"]
        if source["kind"] == "platform" and attrs["value_type"] != "string":
            raise serializers.ValidationError("平台数据源参数只支持单选标量声明。")
        category = source.get("field_category")
        if category == FieldCategory.TIME_RANGE_SELECT or attrs["value_type"] == "time_range":
            if (
                category != FieldCategory.TIME_RANGE_SELECT
                or attrs["value_type"] != "time_range"
                or "split_config" not in attrs
                or "multiple" in source
            ):
                raise serializers.ValidationError("时间区间需要时间范围来源及起止参数名，不能声明多选。")
        elif "split_config" in attrs:
            raise serializers.ValidationError("只有时间区间可以声明起止参数名。")
        elif attrs["value_type"] == "string_list":
            if category not in {FieldCategory.PERSON_SELECT, FieldCategory.MULTISELECT} or not source.get("multiple"):
                raise serializers.ValidationError("字符串列表仅支持声明为多选的人员选择器或下拉选择器。")
        elif source.get("multiple") or category == FieldCategory.MULTISELECT:
            raise serializers.ValidationError("字符串参数需要单选字段。")
        return attrs


class ToolDataSourceListItemSerializer(serializers.Serializer):
    uid = serializers.UUIDField()
    name = serializers.CharField()
    parameter_schema = ToolDataSourceParameterSerializer(many=True)


class ToolDataSourceQueryRequestSerializer(OptionalScopeQuerySerializer):
    namespace = serializers.CharField(max_length=255)
    uid = serializers.CharField(max_length=64, required=False)
    raw_name = serializers.CharField(required=False)
    data_source_uid = serializers.UUIDField(required=False)
    params = serializers.DictField()

    def validate(self, attrs):
        attrs = super().validate(attrs)
        has_tool = "uid" in attrs or "raw_name" in attrs
        if has_tool:
            if "data_source_uid" in attrs:
                raise serializers.ValidationError("工具 UID 和数据源 UID 只能使用其中一种定位方式。")
            if "uid" not in attrs or "raw_name" not in attrs:
                raise serializers.ValidationError("已保存工具查询必须同时指定 uid 和 raw_name。")
            if not attrs.get("scope_type"):
                raise serializers.ValidationError({"scope_type": "已保存工具查询必须指定当前范围。"})
        elif "data_source_uid" not in attrs:
            raise serializers.ValidationError({"data_source_uid": "草稿查询必须指定数据源 UID。"})
        return attrs


@extend_schema_field({"oneOf": [{"type": "string"}, {"type": "number"}, {"type": "boolean"}]})
class ToolDataSourceCandidateValueField(serializers.JSONField):
    """保留候选值的原始 JSON 标量类型，供依赖查询和正式执行回传。"""


class ToolDataSourceCandidateSerializer(serializers.Serializer):
    value = ToolDataSourceCandidateValueField()
    label = serializers.CharField()


class ToolDataSourceQueryResponseSerializer(serializers.Serializer):
    items = ToolDataSourceCandidateSerializer(many=True)


class ToolFavoriteReqSerializer(serializers.Serializer):
    """工具收藏请求序列化器"""

    uid = serializers.CharField(label=gettext_lazy("工具 UID"))
    favorite = serializers.BooleanField(label=gettext_lazy("收藏"))


class ToolFavoriteRespSerializer(serializers.Serializer):
    """工具收藏响应序列化器"""

    favorite = serializers.BooleanField(label=gettext_lazy("是否收藏"))


class GetToolDetailByNameAPIGWRequestSerializer(serializers.Serializer):
    """通过名称获取工具详情请求序列化器(APIGW)"""

    name = serializers.CharField(label=gettext_lazy("工具名称"))


class GetMCPToolDetailByNameRequestSerializer(GetToolDetailByNameAPIGWRequestSerializer):
    """MCP 用户态按命名空间和名称获取工具详情请求序列化器。"""

    namespace = serializers.CharField(label=gettext_lazy("命名空间"))


_MCP_TOOL_INPUT_KEYS = (
    "raw_name",
    "display_name",
    "description",
    "required",
    "field_category",
    "choices",
    "is_show",
    "default_value",
    "raw_default_value",
    "is_default_value",
)


def _project_mcp_tool_output_field(field):
    result = {key: field[key] for key in ("raw_name", "display_name", "description", "json_path") if key in field}
    field_config = field.get("field_config")
    if isinstance(field_config, dict):
        result["field_config"] = {
            key: value
            for key, value in {
                "field_type": field_config.get("field_type"),
                "output_fields": [
                    _project_mcp_tool_output_field(item) for item in field_config.get("output_fields", [])
                ],
            }.items()
            if value not in (None, [])
        }
    drill_config = field.get("drill_config")
    if isinstance(drill_config, list):
        result["drill_config"] = [
            {
                key: value
                for key, value in {
                    "tool": {
                        key: item.get("tool", {}).get(key)
                        for key in ("uid", "version")
                        if item.get("tool", {}).get(key) is not None
                    },
                    "drill_name": item.get("drill_name"),
                    "config": [
                        {
                            key: variable[key]
                            for key in ("target_value_type", "target_value", "source_field")
                            if key in variable
                        }
                        for variable in item.get("config", [])
                    ],
                }.items()
                if value not in (None, {}, [])
            }
            for item in drill_config
        ]
    return result


def project_mcp_tool_config(tool_type, config):
    """构造 Agent 调用所需的工具配置白名单，禁止透传执行实现与凭证。"""
    input_variables = []
    for variable in config.get("input_variable", []):
        projected = {key: variable[key] for key in _MCP_TOOL_INPUT_KEYS if key in variable}
        if not projected.get("is_show", True):
            for key in ("default_value", "raw_default_value", "is_default_value"):
                projected.pop(key, None)
        input_variables.append(projected)

    result = {"input_variable": input_variables}
    if tool_type == ToolTypeEnum.DATA_SEARCH.value:
        result["output_fields"] = [_project_mcp_tool_output_field(field) for field in config.get("output_fields", [])]
    elif tool_type == ToolTypeEnum.API.value:
        output_config = config.get("output_config") or {}
        result["output_config"] = {
            "enable_grouping": output_config.get("enable_grouping", False),
            "groups": [
                {
                    key: value
                    for key, value in {
                        "name": group.get("name"),
                        "output_fields": [
                            _project_mcp_tool_output_field(field) for field in group.get("output_fields", [])
                        ],
                    }.items()
                    if value not in (None, [])
                }
                for group in output_config.get("groups", [])
            ],
        }
    return result


class MCPToolDetailResponseSerializer(serializers.ModelSerializer):
    """Agent 安全调用契约，只暴露入参、出参与下钻映射。"""

    config = serializers.JSONField()

    class Meta:
        model = Tool
        fields = ["uid", "name", "tool_type", "version", "description", "namespace", "config"]

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data["config"] = project_mcp_tool_config(instance.tool_type, instance.config or {})
        return data


class GetToolInputVariableCandidatesRequestSerializer(serializers.Serializer):
    """获取工具输入变量候选项请求序列化器"""

    uid = serializers.CharField(label=gettext_lazy("工具 UID"))
    raw_name = serializers.CharField(label=gettext_lazy("输入变量名"))
