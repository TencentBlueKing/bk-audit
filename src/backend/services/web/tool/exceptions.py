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
from typing import Any, Sequence

from django.utils.translation.trans_null import gettext_lazy

from apps.exceptions import CoreException
from services.web.tool.constants import FieldCategory


class ToolException(CoreException):
    MODULE_CODE = CoreException.Modules.TOOL


class DataSearchSimpleModeNotSupportedError(ToolException):
    MESSAGE = gettext_lazy("当前暂不支持 '简易模式'(simple) 的数据查询工具")
    STATUS_CODE = 400
    ERROR_CODE = "001"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)


class DataSearchTablePermission(ToolException):
    STATUS_CODE = 409
    ERROR_CODE = "003"
    MESSAGE = gettext_lazy("用户{user}没有权限访问数据源{data_source}")

    def __init__(self, user, data_source, *args, **kwargs):
        # note 为在原报错基础上追加的补充提示，保留“用户X没有权限访问数据源Y”原句，避免整条覆盖丢失上下文。
        note = kwargs.pop("note", None)
        message = kwargs.pop("message", None) or self.MESSAGE.format(user=user, data_source=data_source)
        if note:
            message = f"{message}，{note}"
        self.MESSAGE = message
        super().__init__(*args, message=message, **kwargs)


class InputVariableMissingError(ToolException):
    """
    输入变量缺失
    """

    STATUS_CODE = 400
    ERROR_CODE = "004"
    MESSAGE = gettext_lazy("输入变量“{var_name}”必填")

    def __init__(self, var_name: str, *args, **kwargs):
        self.MESSAGE = self.MESSAGE.format(var_name=var_name)
        super().__init__(*args, **kwargs)


class InputVariableValueError(ToolException):
    """
    用户提供的变量值错误的基类异常。
    """

    STATUS_CODE = 400
    ERROR_CODE = "005"
    MESSAGE = gettext_lazy("用户输入变量值无效")


class InvalidVariableFormatError(InputVariableValueError):
    """
    当变量值的格式不正确时抛出。
    (例如，无效的日期字符串，非数字的值)
    """

    ERROR_CODE = "006"
    MESSAGE = gettext_lazy("变量类型“{var_type}”的值“{value}”格式无效")

    def __init__(self, var_type: FieldCategory, value: Any, *args, **kwargs):
        self.MESSAGE = self.MESSAGE.format(var_type=var_type.label, value=value)
        super().__init__(*args, **kwargs)


class InvalidVariableStructureError(InputVariableValueError):
    """
    当变量值的结构不正确时抛出。
    (例如，期望一个列表，但收到了一个字符串)
    """

    ERROR_CODE = "007"
    MESSAGE = gettext_lazy("变量类型“{var_type}”的值结构无效: 期望“{expected_structure}”,但收到的是“{actual_type}”")

    def __init__(self, var_type: FieldCategory, expected_structure: str, value: Any, *args, **kwargs):
        actual_type = type(value).__name__
        self.MESSAGE = self.MESSAGE.format(
            var_type=var_type.label, expected_structure=expected_structure, actual_type=actual_type
        )
        super().__init__(*args, **kwargs)


class VariableHasNoParseFunction(ToolException):
    """
    变量没有解析函数
    """

    STATUS_CODE = 500
    ERROR_CODE = "008"
    MESSAGE = gettext_lazy("变量类型“{var_type}”没有解析函数")

    def __init__(self, var_type: FieldCategory, *args, **kwargs):
        self.MESSAGE = self.MESSAGE.format(var_type=var_type.label)
        super().__init__(*args, **kwargs)


class ParseVariableError(ToolException):
    """
    解析变量异常
    """

    STATUS_CODE = 500
    ERROR_CODE = "009"
    MESSAGE = gettext_lazy("解析变量类型“{var_type}”的值“{value}”异常,请联系系统管理员")

    def __init__(self, var_type: FieldCategory, value: str, *args, **kwargs):
        self.MESSAGE = self.MESSAGE.format(var_type=var_type.label, value=value)
        super().__init__(*args, **kwargs)


class BkbaseApiRequestError(ToolException):
    """
    bkbase api 请求异常
    """

    STATUS_CODE = 500
    ERROR_CODE = "010"
    MESSAGE = gettext_lazy("bkbase 查询异常;执行 SQL：{sql}")

    def __init__(self, sql: str, *args, **kwargs):
        self.MESSAGE = self.MESSAGE.format(sql=sql)
        super().__init__(*args, **kwargs)


class BkVisionSearchPermissionProhibited(ToolException):
    STATUS_CODE = 409
    ERROR_CODE = "011"
    MESSAGE = gettext_lazy("用户{user}没有权限访问嵌入图表{share_uid}")

    def __init__(self, user, share_uid, *args, **kwargs):
        self.MESSAGE = self.MESSAGE.format(user=user, share_uid=share_uid)
        super().__init__(*args, **kwargs)


class ToolDoesNotExist(ToolException):
    """
    工具不存在
    """

    STATUS_CODE = 404
    ERROR_CODE = "012"
    MESSAGE = gettext_lazy("工具不存在")


class ToolTypeNotSupport(ToolException):
    """
    工具类型不支持
    """

    STATUS_CODE = 400
    ERROR_CODE = "013"
    MESSAGE = gettext_lazy("工具类型不支持")


class ApiToolExecuteError(ToolException):
    """
    API 工具执行异常
    """

    STATUS_CODE = 400
    ERROR_CODE = "014"
    MESSAGE = gettext_lazy("请求第三方接口失败：[{status_code}] {detail}")

    def __init__(self, status_code: int, detail: str, *args, **kwargs):
        self.status_code = status_code
        self.detail = detail
        message = kwargs.pop("message", None) or self.MESSAGE.format(status_code=status_code, detail=detail)
        self.MESSAGE = message
        super().__init__(*args, message=message, **kwargs)


class SceneToolNotExist(ToolException):
    MESSAGE = gettext_lazy("场景工具不存在")
    STATUS_CODE = 404
    ERROR_CODE = "015"


class SceneToolCannotDelete(ToolException):
    MESSAGE = gettext_lazy("已上架的工具不可删除")
    STATUS_CODE = 400
    ERROR_CODE = "016"


class SmartPageDataSourceNotFound(ToolException):
    """
    智能页面数据源不存在
    """

    STATUS_CODE = 400
    ERROR_CODE = "017"
    MESSAGE = gettext_lazy("数据源 {data_source_name} 不存在")

    def __init__(self, data_source_name: str, *args, **kwargs):
        self.MESSAGE = self.MESSAGE.format(data_source_name=data_source_name)
        super().__init__(*args, **kwargs)


class SmartPageDataSourceTypeNotSupport(ToolException):
    """
    智能页面数据源类型不支持
    """

    STATUS_CODE = 400
    ERROR_CODE = "018"
    MESSAGE = gettext_lazy("数据源类型 {data_source_type} 不支持")

    def __init__(self, data_source_type: str, *args, **kwargs):
        self.MESSAGE = self.MESSAGE.format(data_source_type=data_source_type)
        super().__init__(*args, **kwargs)


class SmartPageBindParamMissingError(ToolException):
    """
    智能页面模板参数缺失
    """

    STATUS_CODE = 400
    ERROR_CODE = "019"
    MESSAGE = gettext_lazy("模板参数 {param_name} 缺失")

    def __init__(self, param_name: str, *args, **kwargs):
        self.MESSAGE = self.MESSAGE.format(param_name=param_name)
        super().__init__(*args, **kwargs)


class SmartPageSqlTemplateRenderError(ToolException):
    """
    SQL 模板渲染异常
    """

    STATUS_CODE = 400
    ERROR_CODE = "020"
    MESSAGE = gettext_lazy("SQL 模板渲染异常: {detail}")

    def __init__(self, detail: str, *args, **kwargs):
        self.MESSAGE = self.MESSAGE.format(detail=detail)
        super().__init__(*args, **kwargs)


class SmartPageSqlSecurityCheckError(ToolException):
    """
    SQL 安全校验不通过
    """

    STATUS_CODE = 400
    ERROR_CODE = "021"
    MESSAGE = gettext_lazy("SQL 安全校验不通过: {detail}")

    def __init__(self, detail: str, *args, **kwargs):
        self.MESSAGE = self.MESSAGE.format(detail=detail)
        super().__init__(*args, **kwargs)


class InputVariableNotFoundError(ToolException):
    """输入变量不存在"""

    STATUS_CODE = 400
    ERROR_CODE = "023"
    MESSAGE = gettext_lazy("输入变量 {raw_name} 不存在")

    def __init__(self, raw_name: str, *args, **kwargs):
        self.MESSAGE = self.MESSAGE.format(raw_name=raw_name)
        super().__init__(*args, **kwargs)


class InputVariableDataSourceNotConfiguredError(ToolException):
    """输入变量未配置 data_source"""

    STATUS_CODE = 400
    ERROR_CODE = "024"
    MESSAGE = gettext_lazy("输入变量 {raw_name} 未配置 data_source，无法获取候选项")

    def __init__(self, raw_name: str, *args, **kwargs):
        self.MESSAGE = self.MESSAGE.format(raw_name=raw_name)
        super().__init__(*args, **kwargs)


class ToolUsedByStrategyError(ToolException):
    """工具被策略字段下钻引用，不允许停用或删除的异常基类

    只返回结构化数据（data.strategy_names），提示语由前端按需拼装，后端不产出成品文案。
    """

    STATUS_CODE = 400
    MESSAGE = gettext_lazy("工具被策略引用")

    def __init__(self, strategy_names: Sequence[str] | None = None, *args, **kwargs):
        strategy_names = [name for name in (strategy_names or []) if name]
        kwargs.setdefault("data", {"strategy_names": strategy_names})
        super().__init__(*args, **kwargs)


class ToolUsedByStrategyCannotDisable(ToolUsedByStrategyError):
    """工具被策略字段下钻引用，无法停用"""

    MESSAGE = gettext_lazy("工具被策略引用，无法停用")
    ERROR_CODE = "025"


class ToolUsedByStrategyCannotDelete(ToolUsedByStrategyError):
    """工具被策略字段下钻引用，无法删除"""

    MESSAGE = gettext_lazy("工具被策略引用，无法删除")
    ERROR_CODE = "026"


class ToolExecutionUnavailable(ToolException):
    """服务已声明新协议，实际处理尚未开启。"""

    STATUS_CODE = 501
    ERROR_CODE = "027"
    MESSAGE = gettext_lazy("工具执行扩展功能尚未开放")


class ToolDataSourceDoesNotExist(ToolException):
    STATUS_CODE = 404
    ERROR_CODE = "028"
    MESSAGE = gettext_lazy("工具候选数据源不存在")
