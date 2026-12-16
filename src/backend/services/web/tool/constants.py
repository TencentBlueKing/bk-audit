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
import abc
from typing import Annotated, Any, Dict, List, Literal, Optional, Union

from django.utils.translation import gettext, gettext_lazy
from drf_pydantic import BaseModel
from pydantic import Field as PydanticField
from pydantic import field_validator, model_validator
from rest_framework.fields import CharField, DictField, JSONField, ListField
from typing_extensions import TypedDict

from apps.meta.models import EnumMappingRelatedType
from core.choices import TextChoices, register_choices
from core.utils.data import validate_unique_keys


@register_choices("api_tool_error_type")
class ApiToolErrorType(TextChoices):
    """
    API工具执行错误类型
    """

    NONE = "none", gettext_lazy("无异常")
    NON_JSON_RESPONSE = "non_json_response", gettext_lazy("响应非 JSON")
    REQUEST_ERROR = "request_error", gettext_lazy("请求异常")


@register_choices("ToolType")
class ToolTypeEnum(TextChoices):
    """
    工具类型
    """

    DATA_SEARCH = "data_search", gettext_lazy("数据查询")
    API = "api", gettext_lazy("API")
    BK_VISION = "bk_vision", gettext_lazy("BK Vision")
    SMART_PAGE = "smart_page", gettext_lazy("智能页面")


# ==========================================
# SQL 工具配置
# ==========================================


@register_choices("DataSearchConfigType")
class DataSearchConfigTypeEnum(TextChoices):
    """
    数据查询配置类型
    """

    SIMPLE = "simple", gettext_lazy("简易模式")
    SQL = "sql", gettext_lazy("SQL模式")


@register_choices("FieldCategory")
class FieldCategory(TextChoices):
    """
    字段类别(前端类型)
    """

    INPUT = "input", gettext_lazy("输入框")
    NUMBER_INPUT = "number_input", gettext_lazy("数字输入框")
    TIME_RANGE_SELECT = "time_range_select", gettext_lazy("时间范围选择器")
    TIME_SELECT = "time_select", gettext_lazy("时间选择器")
    PERSON_SELECT = "person_select", gettext_lazy("人员选择器")
    SINGLE_PERSON_SELECT = "single_person_select", gettext_lazy("单选人员选择器")
    MULTISELECT = "multiselect", gettext_lazy("下拉列表")


@register_choices("TargetValueType")
class TargetValueTypeEnum(TextChoices):
    """
    下钻目标值类型枚举
    """

    FIXED_VALUE = "fixed_value", gettext_lazy("固定值")
    FIELD = "field", gettext_lazy("字段")


# 用户画像工具 - 账号类型常量
PROFILE_ACCOUNT_TYPE_CTX = "form_ctx"
PROFILE_ACCOUNT_TYPE_OPENID = "form_openid"
PROFILE_ACCOUNT_TYPE_WECHAT = "form_wechat"
PROFILE_ACCOUNT_TYPE_QQ = "form_qq"

PROFILE_ACCOUNT_TYPES = [
    PROFILE_ACCOUNT_TYPE_CTX,
    PROFILE_ACCOUNT_TYPE_OPENID,
    PROFILE_ACCOUNT_TYPE_WECHAT,
    PROFILE_ACCOUNT_TYPE_QQ,
]


class UsageLimits(BaseModel):
    """使用限制配置

    结构示例：
    {
        "scenes": {
            "场景ID1": {"account_type": ["form_openid", "form_wechat"]},
            "场景ID2": {"account_type": ["form_ctx"]}
        },
        "systems": {
            "系统ID1": {"account_type": ["form_openid"]}
        }
    }
    """

    scenes: Annotated[
        Dict[str, Dict[str, Union[str, int, float, bool, dict, list, None]]], DictField()
    ] = PydanticField(
        default_factory=dict,
        title=gettext_lazy("场景级别使用限制"),
        description=gettext_lazy("工具配置中场景下的使用限制"),
    )
    systems: Annotated[
        Dict[str, Dict[str, Union[str, int, float, bool, dict, list, None]]], DictField()
    ] = PydanticField(
        default_factory=dict,
        title=gettext_lazy("系统级别使用限制"),
        description=gettext_lazy("工具配置中系统下的使用限制"),
    )

    @field_validator("scenes", "systems")
    @classmethod
    def validate_account_type_values(cls, v):
        """校验 account_type 的值是否属于合法集合

        注意：account_type 不配置表示「全部可用」，配置为空列表 [] 不允许（至少选择 1 个）。
        account_type 为 null 时跳过校验（视为未配置）。
        """
        valid_types = set(PROFILE_ACCOUNT_TYPES)
        for scope_id, limits in v.items():
            if not isinstance(limits, dict):
                continue
            account_type_values = limits.get("account_type")
            # null 或未配置都视为未配置，跳过校验
            if account_type_values is None:
                continue
            if not isinstance(account_type_values, list):
                raise ValueError(gettext("account_type 必须是列表"))
            if len(account_type_values) == 0:
                raise ValueError(gettext("account_type 不能为空列表，至少选择 1 个允许的账号类型"))
            for value in account_type_values:
                if value not in valid_types:
                    raise ValueError(
                        gettext("无效的账号类型: %(value)s，合法值为: %(valid_types)s")
                        % {"value": value, "valid_types": ", ".join(sorted(valid_types))}
                    )
        return v


class DefaultValueOverrides(BaseModel):
    """参数默认值覆盖配置（位于 config 层级）

    结构示例（覆盖配置以 raw_name 为键）：
    {
        "scenes": {
            "场景ID1": {"raw_name1": "默认值1", "raw_name2": "默认值2"},
            "场景ID2": {"raw_name1": "默认值3"}
        },
        "systems": {
            "系统ID1": {"raw_name1": "默认值4"}
        }
    }
    """

    scenes: Annotated[
        Dict[str, Dict[str, Union[str, int, float, bool, dict, list, None]]], DictField()
    ] = PydanticField(default_factory=dict, title=gettext_lazy("场景级别默认值覆盖"), description=gettext_lazy("工具配置中场景下的默认值"))
    systems: Annotated[
        Dict[str, Dict[str, Union[str, int, float, bool, dict, list, None]]], DictField()
    ] = PydanticField(default_factory=dict, title=gettext_lazy("系统级别默认值覆盖"), description=gettext_lazy("工具配置中系统下的默认值"))


class DataSearchBaseField(BaseModel, abc.ABC):
    """
    数据查询基本字段
    """

    raw_name: str = PydanticField(title=gettext_lazy("字段名"))
    display_name: str = PydanticField(title=gettext_lazy("显示名"))
    description: str = PydanticField(default_factory=str, title=gettext_lazy("字段描述"))


class ChoiceItem(TypedDict):
    key: str
    name: Any


class EnumMappingConfig(BaseModel):
    """工具枚举映射配置"""

    collection_id: Optional[str] = PydanticField(
        default="auto-generate",
        description="枚举集合ID（自动生成，无需手动指定）",
        max_length=255,
        allow_mutation=False,
    )
    mappings: List[Dict[str, str]] = PydanticField(
        default_factory=list, description="枚举键值对列表，格式：[{'key': '1', 'name': 'Active'}]"
    )
    related_type: EnumMappingRelatedType = PydanticField(
        EnumMappingRelatedType.TOOL, description="关联类型（固定为'tool'）", allow_mutation=False
    )
    related_object_id: Optional[str] = PydanticField(
        default="uid", description="关联工具UID", max_length=255, allow_mutation=False
    )


class SQLDataSearchInputVariable(DataSearchBaseField):
    """
    SQL数据查询输入变量
    """

    required: bool  # 是否必填
    field_category: FieldCategory  # 字段类别(前端类型)
    choices: List[ChoiceItem] = PydanticField(default_factory=list)  # 字段选项(用于不同字段类别下前端展示配置)
    default_value: Annotated[
        Union[str, int, float, bool, dict, list, None], JSONField(allow_null=True)
    ] = PydanticField(None, description="字段默认值")
    is_show: bool = PydanticField(True, title=gettext_lazy("用户是否可见"))

    @field_validator('choices')
    @classmethod
    def validate_choices(cls, v):
        return validate_unique_keys(v, key_field='key', error_msg=lambda val: f"选项值 '{val}' 已存在")


class Tool(BaseModel):
    """
    工具
    """

    uid: str  # 工具UID
    version: int  # 工具版本


class ToolDrillConfig(BaseModel):
    """
    工具下钻配置
    """

    target_value_type: TargetValueTypeEnum
    target_field_type: Annotated[
        Optional[str], CharField(allow_blank=True, allow_null=True, default=None)
    ] = PydanticField("", description="引用字段类型用于前端区分字段")
    target_value: Annotated[Union[str, int, float, bool, dict, list], JSONField(allow_null=True)] = PydanticField(
        None, description="固定值/引用字段"
    )
    source_field: str  # 工具变量


class DrillConfig(BaseModel):
    """
    数据查询下钻配置
    """

    tool: Tool
    config: List[ToolDrillConfig] = PydanticField(default_factory=list)
    drill_name: Annotated[Optional[str], CharField(allow_blank=True, allow_null=True, default=None)] = PydanticField(
        None, description="下钻工具名称"
    )


class TableOutputField(DataSearchBaseField):
    """
    数据查询表格输出字段
    """

    drill_config: Optional[List[DrillConfig]] = None  # 下钻配置
    enum_mappings: Optional[EnumMappingConfig] = None


class SQLDataSearchOutputField(TableOutputField):
    """
    SQL数据查询输出字段
    """

    pass


class Table(BaseModel):
    table_name: str  # 表名


class SQLDataSearchConfig(BaseModel):
    """
    SQL模式数据查询配置 -- 当工具为数据检索且配置类型为 SQL 类型时使用
    """

    sql: str = PydanticField(title="SQL语句")
    referenced_tables: List[Table]  # RT表
    input_variable: List[SQLDataSearchInputVariable]  # 输入变量
    output_fields: List[SQLDataSearchOutputField]  # 输出字段
    default_value_overrides: DefaultValueOverrides = PydanticField(
        default_factory=DefaultValueOverrides, title=gettext_lazy("参数默认值覆盖")
    )


# ==========================================
# Bkvision 工具配置
# ==========================================


@register_choices("BKVisionFieldCategory")
class BKVisionFieldCategory(TextChoices):
    """
    BK Vision字段类别(前端类型)
    """

    BUTTON = "button", gettext_lazy("按钮")
    CASCADER = "cascader", gettext_lazy("级联选择器")
    INPUTER = "inputer", gettext_lazy("输入框")
    RADIOS = "radios", gettext_lazy("单选按钮组")
    SELECTOR = "selector", gettext_lazy("选择器")
    TIME_PICKER = "time-picker", gettext_lazy("时间选择器")
    TIME_RANGER = "time-ranger", gettext_lazy("时间范围选择器")
    VARIABLE = "variable", gettext_lazy("变量")


class BKVisionInputVariable(DataSearchBaseField):
    """
    BK Vision输入变量
    """

    field_category: BKVisionFieldCategory  # 字段类别(前端类型)
    required: bool = PydanticField(True, description="是否必填")
    default_value: Annotated[
        Union[str, int, float, bool, dict, list, None], JSONField(allow_null=True)
    ] = PydanticField(None, description="字段默认值")
    raw_default_value: Annotated[
        Union[str, int, float, bool, dict, list, None], JSONField(allow_null=True)
    ] = PydanticField(None, description="原始字段默认值")
    is_default_value: bool = PydanticField(True, description="是否默认值")


class BkVisionConfig(BaseModel):
    """
    BK Vision配置 -- 当工具为 BK Vision时使用
    """

    uid: str  # BK Vision 图表ID
    input_variable: List[BKVisionInputVariable] = PydanticField(default_factory=list)  # 输入变量
    default_value_overrides: DefaultValueOverrides = PydanticField(
        default_factory=DefaultValueOverrides, title=gettext_lazy("参数默认值覆盖")
    )


class ToolTagsEnum(TextChoices):
    """
    工具特殊展示标签
    """

    ALL_TOOLS = "-3", gettext_lazy("全部工具")
    MY_CREATED_TOOLS = "-4", gettext_lazy("我创建的")
    RECENTLY_USED_TOOLS = "-5", gettext_lazy("最近使用")
    FAVORITE_TOOLS = "-6", gettext_lazy("我的收藏")


# ==========================================
# Api 工具配置
# ==========================================


@register_choices("api_auth_method")
class ApiAuthMethod(TextChoices):
    """
    API认证方法
    """

    BK_APP_AUTH = "bk_app_auth", gettext_lazy("蓝鲸应用认证")
    IEOP_AUTH = "ieop_auth", gettext_lazy("IEOP认证")
    NONE = "none", gettext_lazy("无认证")


class BkAppAuthConfig(BaseModel):
    """蓝鲸认证需要的具体字段"""

    bk_app_code: str = PydanticField(..., description="应用ID")
    bk_app_secret: str = PydanticField(..., description="应用密钥")


class BkAuthItem(BaseModel):
    method: Literal[ApiAuthMethod.BK_APP_AUTH] = ApiAuthMethod.BK_APP_AUTH
    config: BkAppAuthConfig  # 这里的 config 强类型约束为 BkAppAuthConfigSchema


class IEOPAuthConfig(BaseModel):
    """IEOP认证需要的具体字段"""

    app_code: str = PydanticField(..., description="应用Code")
    app_secret: str = PydanticField(..., description="应用密钥")
    operator: str = PydanticField(default="", description="操作人（可选）")
    secret_id: str = PydanticField(..., description="密钥ID（用于HMAC签名）")
    secret_key: str = PydanticField(..., description="密钥Key（用于HMAC签名）")


class IEOPAuthItem(BaseModel):
    method: Literal[ApiAuthMethod.IEOP_AUTH] = ApiAuthMethod.IEOP_AUTH
    config: IEOPAuthConfig  # 这里的 config 强类型约束为 IEOPAuthConfig


class NoAuthItem(BaseModel):
    method: Literal[ApiAuthMethod.NONE] = ApiAuthMethod.NONE


class ParamField(BaseModel):
    """
    参数字段
    """

    key: str = PydanticField(title=gettext_lazy("参数字段"))
    value: str = PydanticField(title=gettext_lazy("参数值"))
    description: str = PydanticField(title=gettext_lazy("参数描述"), default_factory=str)


class ApiRequestMethod(TextChoices):
    """
    API请求方法
    """

    GET = "GET", gettext_lazy("GET")
    POST = "POST", gettext_lazy("POST")


class ApiConfig(BaseModel):
    """
    API配置 -- 当工具为 API 时使用
    """

    url: str = PydanticField(title=gettext_lazy("请求地址"))
    method: ApiRequestMethod = PydanticField(title=gettext_lazy("请求方法"))
    # 这里定义 auth_config 可以是上面定义的任意一种 Item
    # discriminator="method" 告诉 Pydantic：
    # "请先看 method 字段的值，如果是 'bk_app_auth'，就用 BkAuthItem 来校验"
    auth_config: Annotated[Union[BkAuthItem, IEOPAuthItem, NoAuthItem], DictField()] = PydanticField(
        title=gettext_lazy("认证配置"), discriminator="method"
    )
    headers: List[ParamField] = PydanticField(title=gettext_lazy("请求头"))

    @field_validator('headers')
    @classmethod
    def validate_unique_headers(cls, v):
        return validate_unique_keys(v, key_field='key', error_msg=lambda key: gettext("请求头%s重复") % key)


@register_choices("api_variable_position")
class ApiVariablePosition(TextChoices):
    """
    API变量位置
    """

    QUERY = "query", gettext_lazy("查询参数")
    PATH = "path", gettext_lazy("路径参数")
    BODY = "body", gettext_lazy("请求体")


class ApiInputVariableBase(DataSearchBaseField):
    """
    输入变量
    """

    required: bool = PydanticField(title=gettext_lazy("是否必填"))
    var_name: str = PydanticField(min_length=1, title=gettext_lazy("请求参数名"))
    field_category: FieldCategory = PydanticField(title=gettext_lazy("前端类型"))
    default_value: Annotated[
        Union[str, int, float, bool, dict, list, None], JSONField(allow_null=True)
    ] = PydanticField(None, title=gettext_lazy("字段默认值"))
    is_show: bool = PydanticField(title=gettext_lazy("用户是否可见"))
    position: ApiVariablePosition = PydanticField(title=gettext_lazy("变量位置"))

    def to_request_params(self, parsed_value: Any):
        """
        将解析后的值转换为请求参数列表

        :param parsed_value: 经过 ApiVariableParser 解析后的值
        :return: 请求参数条目列表
        """
        from services.web.tool.executor.model import ApiRequestParam

        return [
            ApiRequestParam(
                name=self.var_name,
                value=parsed_value,
                position=self.position,
            )
        ]


class ApiStandardInputVariable(ApiInputVariableBase):
    """
    标准输入变量
    """

    field_category: Literal[
        FieldCategory.INPUT,
        FieldCategory.NUMBER_INPUT,
        FieldCategory.TIME_SELECT,
        FieldCategory.PERSON_SELECT,
        FieldCategory.SINGLE_PERSON_SELECT,
    ] = PydanticField(title=gettext_lazy("前端类型"))


class ApiSelectInputVariable(ApiInputVariableBase):
    """
    选择输入变量
    """

    field_category: Literal[FieldCategory.MULTISELECT] = FieldCategory.MULTISELECT
    choices: List[ChoiceItem] = PydanticField(
        default_factory=list,
        title=gettext_lazy("字段选项"),
        description=gettext_lazy("用于不同字段类别下前端展示配置"),
    )

    @field_validator('choices')
    @classmethod
    def validate_choices(cls, v):
        return validate_unique_keys(v, key_field='key', error_msg=lambda key: gettext("选项值 %s 重复") % key)


class TimeRangeSplitConfig(BaseModel):
    """
    时间范围分割配置
    """

    start_field: str = PydanticField(min_length=1, title=gettext_lazy("开始时间参数名"))
    end_field: str = PydanticField(min_length=1, title=gettext_lazy("结束时间参数名"))


class TimeRangeInputVariable(ApiInputVariableBase):
    """
    时间范围变量 (特有逻辑)
    """

    field_category: Literal[FieldCategory.TIME_RANGE_SELECT] = FieldCategory.TIME_RANGE_SELECT
    var_name: Optional[str] = None
    # 时间范围分割配置
    split_config: TimeRangeSplitConfig = PydanticField(title=gettext_lazy("时间范围分割配置"))

    def to_request_params(self, parsed_value: Any):
        """
        时间范围变量会拆分为开始时间和结束时间两个参数

        :param parsed_value: 包含 start 和 end 属性的时间范围值
        :return: 包含开始时间和结束时间的请求参数列表
        """

        from services.web.tool.executor.model import ApiRequestParam

        return [
            ApiRequestParam(
                name=self.split_config.start_field,
                value=parsed_value.start,
                position=self.position,
            ),
            ApiRequestParam(
                name=self.split_config.end_field,
                value=parsed_value.end,
                position=self.position,
            ),
        ]


class ApiOutputFieldType(TextChoices):
    """
    API输出字段类型
    """

    KV = "kv", gettext_lazy("键值对")
    TABLE = "table", gettext_lazy("表格")


class KvOutputField(BaseModel):
    """
    KV 类型：没有额外的配置
    """

    field_type: Literal[ApiOutputFieldType.KV] = ApiOutputFieldType.KV


class ApiJsonField(TableOutputField):
    """
    API JSON 字段
    """

    json_path: str = PydanticField(
        title=gettext_lazy("字段路径"),
        description=gettext_lazy("完整的 JSON 路径，例如：'data.items.status'，用于唯一标识字段位置"),
    )


class ApiTableOutputField(ApiJsonField):
    """API 表格内部列定义"""

    pass


class ApiPaginationField(ApiJsonField):
    """API 分页字段选择"""

    pass


class TableFieldTypeConfig(BaseModel):
    """
    表格字段类型配置
    """

    field_type: Literal[ApiOutputFieldType.TABLE] = ApiOutputFieldType.TABLE
    output_fields: List[ApiTableOutputField] = PydanticField(default_factory=list, title=gettext_lazy("输出字段"))


class ApiOutputField(ApiJsonField):
    """
    API输出字段
    """

    field_config: Annotated[Union[TableFieldTypeConfig, KvOutputField], DictField()] = PydanticField(
        title=gettext_lazy("字段配置"), discriminator="field_type"
    )
    drill_config: Optional[List[DrillConfig]] = PydanticField(None, title=gettext_lazy("下钻配置"))
    enum_mappings: Optional[EnumMappingConfig] = PydanticField(None, title=gettext_lazy("字段值映射配置"))


class ApiOutputGroup(BaseModel):
    """
    API输出分组
    """

    name: str = PydanticField(title=gettext_lazy("分组名"))
    output_fields: List[ApiOutputField] = PydanticField(default_factory=list, title=gettext_lazy("输出字段"))


class ApiPaginationParam(BaseModel):
    """
    API 分页参数
    """

    raw_name: str = PydanticField(min_length=1, title=gettext_lazy("系统内参数名"))
    var_name: str = PydanticField(min_length=1, title=gettext_lazy("请求参数名"))


class ApiPaginationConfig(BaseModel):
    """
    API 分页配置
    """

    list_field: ApiPaginationField = PydanticField(title=gettext_lazy("数据列表字段"))
    total_field: ApiPaginationField = PydanticField(title=gettext_lazy("数据总条数字段"))
    page_param: ApiPaginationParam = PydanticField(title=gettext_lazy("页码参数"))
    page_size_param: ApiPaginationParam = PydanticField(title=gettext_lazy("每页条数参数"))
    default_page: int = PydanticField(1, ge=0, title=gettext_lazy("默认页码"))
    default_page_size: int = PydanticField(10, gt=0, title=gettext_lazy("默认每页条数"))
    position: ApiVariablePosition = PydanticField(ApiVariablePosition.QUERY, title=gettext_lazy("页参数位置"))


class ApiOutputConfiguration(BaseModel):
    """
    API 输出整体配置
    """

    # 1. 分组开关
    enable_grouping: bool = PydanticField(
        title=gettext_lazy("开启输出分组"), description=gettext_lazy("关闭时前端将忽略分组名，直接展示所有字段")
    )

    # 2. 统一的数据结构
    groups: List[ApiOutputGroup] = PydanticField(default_factory=list, title=gettext_lazy("输出分组列表"))
    enable_pagination: bool = PydanticField(False, title=gettext_lazy("启用分页"))
    pagination_config: List[ApiPaginationConfig] = PydanticField(default_factory=list, title=gettext_lazy("分页配置"))
    result_schema: Annotated[Dict[str, Any], JSONField(allow_null=True),] = PydanticField(
        default_factory=dict,
        title=gettext_lazy("调试输出Schema"),
        description=gettext_lazy("前端调试解析出的响应结构，后端不做处理"),
    )

    @field_validator('groups')
    @classmethod
    def validate_unique_groups(cls, v):
        return validate_unique_keys(v, key_field='name', error_msg=lambda key: gettext("分组名 %s 重复") % key)


# API 输入变量
ApiInputVariableUnion = Annotated[
    Union[TimeRangeInputVariable, ApiStandardInputVariable, ApiSelectInputVariable],
    PydanticField(discriminator="field_category"),
]


class ApiToolConfig(BaseModel):
    """
    API工具配置
    """

    api_config: ApiConfig
    input_variable: Annotated[List[ApiInputVariableUnion], ListField(child=DictField())] = PydanticField(
        default_factory=list, title=gettext_lazy("输入变量")
    )
    output_config: ApiOutputConfiguration = PydanticField(title=gettext_lazy("输出配置"))
    default_value_overrides: DefaultValueOverrides = PydanticField(
        default_factory=DefaultValueOverrides, title=gettext_lazy("参数默认值覆盖")
    )

    @field_validator("input_variable")
    @classmethod
    def validate_unique_raw_names(cls, variables):
        return validate_unique_keys(
            variables,
            key_field="raw_name",
            error_msg=lambda key: gettext("输入变量 raw_name %s 重复") % key,
        )

    @model_validator(mode="after")
    def validate_pagination_config(self):
        if self.output_config.enable_pagination and not self.output_config.pagination_config:
            raise ValueError(gettext("启用分页时分页配置不能为空"))

        input_raw_names = {var.raw_name for var in self.input_variable}
        pagination_raw_names = set()
        for pagination in self.output_config.pagination_config:
            pagination_raw_names.add(pagination.page_param.raw_name)
            pagination_raw_names.add(pagination.page_size_param.raw_name)

        duplicated_raw_names = input_raw_names & pagination_raw_names
        if duplicated_raw_names:
            raise ValueError(gettext("分页参数名不能与输入变量 raw_name 重复: %s") % ",".join(sorted(duplicated_raw_names)))

        if len(pagination_raw_names) != len(
            [
                param.raw_name
                for pagination in self.output_config.pagination_config
                for param in [pagination.page_param, pagination.page_size_param]
            ]
        ):
            raise ValueError(gettext("分页参数 raw_name 重复"))

        return self


# ==========================================
# Smart Page 工具配置
# ==========================================


@register_choices("SmartPageDataSourceType")
class SmartPageDataSourceTypeEnum(TextChoices):
    """
    智能页面数据源类型
    """

    SQL_TEMPLATE = "sql_template", gettext_lazy("SQL模板")


SMART_PAGE_BOOL_RENDER_MAPPING = {
    True: "TRUE",
    False: "FALSE",
}

SMART_PAGE_BOOL_TRUE_LITERALS = {"true", "1", "yes", "y"}
SMART_PAGE_BOOL_FALSE_LITERALS = {"false", "0", "no", "n"}


@register_choices("SmartPageBindOutputType")
class SmartPageBindOutputTypeEnum(TextChoices):
    """SQL 模板 bind 输出类型。"""

    AUTO = "auto", gettext_lazy("自动")
    STR = "str", gettext_lazy("字符串")
    INT = "int", gettext_lazy("整数")
    FLOAT = "float", gettext_lazy("浮点数")
    BOOL = "bool", gettext_lazy("布尔值")


SMART_PAGE_BIND_OUTPUT_TYPE_ALIAS_MAPPING = {
    SmartPageBindOutputTypeEnum.AUTO.value: SmartPageBindOutputTypeEnum.AUTO,
    SmartPageBindOutputTypeEnum.STR.value: SmartPageBindOutputTypeEnum.STR,
    "string": SmartPageBindOutputTypeEnum.STR,
    "text": SmartPageBindOutputTypeEnum.STR,
    SmartPageBindOutputTypeEnum.INT.value: SmartPageBindOutputTypeEnum.INT,
    "integer": SmartPageBindOutputTypeEnum.INT,
    SmartPageBindOutputTypeEnum.FLOAT.value: SmartPageBindOutputTypeEnum.FLOAT,
    "double": SmartPageBindOutputTypeEnum.FLOAT,
    SmartPageBindOutputTypeEnum.BOOL.value: SmartPageBindOutputTypeEnum.BOOL,
    "boolean": SmartPageBindOutputTypeEnum.BOOL,
}


class SmartPageSqlTemplateConfig(BaseModel):
    """SQL 模板类型的数据源配置。"""

    data_source_type: Literal[SmartPageDataSourceTypeEnum.SQL_TEMPLATE] = SmartPageDataSourceTypeEnum.SQL_TEMPLATE
    sql_template: str = PydanticField(
        title=gettext_lazy("SQL模板"),
        description=gettext_lazy(
            "基于 Jinja2 的 SQL 模板。支持 has(key) 判断参数是否存在且非空，"
            "支持 bind(key, output_type=None) 渲染参数值。"
            "has(key) 的判断规则为：key 在 params 中存在，且值不为 None 且不为空字符串。"
            "缺参默认值使用 Jinja2 表达式或 if 块，例如："
            "{{ bind(\"gameid\", output_type=\"int\") if has(\"gameid\") else 1329 }}。"
            "模板仅允许通过 has/bind 访问执行参数，不支持直接读取 params。"
            "典型用法：{% if has('username') %} AND username = '{{ bind(\"username\") }}' {% endif %}。"
            "SQL 运算语义由模板自行控制，例如："
            "AND username = '{{ bind(\"username\") }}'、"
            "AND id IN ({{ bind(\"ids\", output_type=\"int\") }})、"
            "AND title LIKE '%{{ bind(\"keyword\") }}%'。"
        ),
    )


class SmartPageBaseDataSourceConfig(BaseModel):
    """智能页面数据源统一公共字段。"""

    name: str = PydanticField(title=gettext_lazy("数据源名称"))
    description: str = PydanticField(default_factory=str, title=gettext_lazy("数据源描述"))
    data_source_type: SmartPageDataSourceTypeEnum = PydanticField(title=gettext_lazy("数据源类型"))


class SmartPageSqlTemplateDataSourceConfig(SmartPageBaseDataSourceConfig):
    """SQL 模板数据源配置。"""

    data_source_type: Literal[SmartPageDataSourceTypeEnum.SQL_TEMPLATE] = SmartPageDataSourceTypeEnum.SQL_TEMPLATE
    config: SmartPageSqlTemplateConfig = PydanticField(title=gettext_lazy("数据源配置"))


SmartPageDataSourceConfigUnion = Annotated[
    Union[SmartPageSqlTemplateDataSourceConfig],
    PydanticField(discriminator="data_source_type"),
]


class SmartPageInputVariable(SQLDataSearchInputVariable):
    """SmartPage 输入变量，复用 SQL 工具变量协议。
    额外增加 data_source 字段，用于引用 data_sources 中已存在的数据源名称，
    以便在配置阶段获取候选项（如游戏列表）。
    """

    data_source: Optional[str] = PydanticField(
        default=None,
        title=gettext_lazy("候选项数据源名称"),
        description=gettext_lazy("引用 data_sources 中已存在的数据源名称，用于配置阶段获取候选项"),
    )


class SmartPageToolConfig(BaseModel):
    """智能页面工具配置"""

    marker_type: Optional[str] = PydanticField(default=None, title=gettext_lazy("页面标记类型"))
    property: Annotated[Dict[str, Any], DictField()] = PydanticField(
        default_factory=dict,
        title=gettext_lazy("业务自定义属性"),
    )
    data_sources: Annotated[List[SmartPageDataSourceConfigUnion], ListField(child=DictField())] = PydanticField(
        default_factory=list,
        title=gettext_lazy("数据源列表"),
    )
    default_value_overrides: DefaultValueOverrides = PydanticField(
        default_factory=DefaultValueOverrides, title=gettext_lazy("参数默认值覆盖")
    )
    usage_limits: UsageLimits = PydanticField(
        default_factory=UsageLimits,
        title=gettext_lazy("使用限制"),
        description=gettext_lazy("使用限制配置"),
    )
    input_variable: Annotated[List[SmartPageInputVariable], ListField(child=DictField())] = PydanticField(
        default_factory=list,
        title=gettext_lazy("输入变量列表"),
    )

    @field_validator("data_sources")
    @classmethod
    def validate_unique_data_source_names(cls, v):
        return validate_unique_keys(
            v,
            key_field="name",
            error_msg=lambda key: gettext("数据源名称 %s 重复") % key,
        )

    @model_validator(mode="after")
    def validate_data_source_reference(self):
        """校验 input_variable.data_source 引用的数据源名称必须存在于 data_sources 中。"""
        if not self.input_variable:
            return self
        data_source_names = {ds.name for ds in self.data_sources}
        for var in self.input_variable:
            if var.data_source and var.data_source not in data_source_names:
                raise ValueError(gettext("输入变量 %s 引用的数据源 %s 不存在") % (var.raw_name, var.data_source))
        return self
