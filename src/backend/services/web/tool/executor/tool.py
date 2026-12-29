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
from typing import Any, Dict, Generic, List, Optional, Type, TypeVar, Union
from urllib.parse import quote, urlsplit

import requests
from bk_resource.exceptions import APIRequestError
from blueapps.utils.logger import logger
from django.conf import settings
from django.utils.translation import gettext
from pydantic import BaseModel

from api.bk_base.constants import UserAuthActionEnum
from core.models import get_request_username
from core.sql.parser.praser import SqlQueryAnalysis
from services.web.bkbase import permissions as bkbase_permissions
from services.web.bkbase import query as bkbase_query
from services.web.scene.constants import ResourceVisibilityType
from services.web.scene.data_filter import SceneDataFilter
from services.web.tool.constants import (
    ApiToolConfig,
    ApiVariablePosition,
    BkVisionConfig,
    DataSearchConfigTypeEnum,
    FieldCategory,
    SmartPageDataSourceConfigUnion,
    SmartPageDataSourceTypeEnum,
    SmartPageSqlTemplateDataSourceConfig,
    SmartPageToolConfig,
    SQLDataSearchConfig,
    SQLDataSearchInputVariable,
    ToolTypeEnum,
)
from services.web.tool.exceptions import (
    ApiToolExecuteError,
    BkbaseApiRequestError,
    DataSearchTablePermission,
    InputVariableMissingError,
    InvalidVariableFormatError,
    SmartPageDataSourceNotFound,
    SmartPageDataSourceTypeNotSupport,
    ToolTypeNotSupport,
)
from services.web.tool.executor.auth import AuthHandlerFactory
from services.web.tool.executor.model import (
    ApiRequestParam,
    ApiToolErrorType,
    APIToolExecuteParams,
    ApiToolExecuteResult,
    BkVisionExecuteResult,
    DataSearchToolExecuteParams,
    DataSearchToolExecuteResult,
    SmartPageExecuteParams,
    SmartPageExecuteResult,
    SmartPageSqlTemplateExecuteResult,
)
from services.web.tool.executor.parser import ApiVariableParser, SqlVariableParser
from services.web.tool.executor.smart_page import render_sql_template
from services.web.tool.models import Tool
from services.web.tool.permissions import check_bkvision_share_permission
from services.web.vision.handlers.query import VisionHandler


class BaseSmartPageDataSourceExecutor(abc.ABC):
    """Smart Page 数据源执行器基类。"""

    @classmethod
    @abc.abstractmethod
    def execute(
        cls,
        executor: "SmartPageExecutor",
        data_source: SmartPageDataSourceConfigUnion,
        params: SmartPageExecuteParams,
    ) -> SmartPageExecuteResult:
        raise NotImplementedError()


class SmartPageSqlTemplateExecutor(BaseSmartPageDataSourceExecutor):
    """SQL 模板数据源执行器。"""

    @classmethod
    def execute(
        cls,
        executor: "SmartPageExecutor",
        data_source: SmartPageSqlTemplateDataSourceConfig,
        params: SmartPageExecuteParams,
    ) -> SmartPageExecuteResult:
        rendered_sql = render_sql_template(data_source.config.sql_template, params.params)

        logger.info(f"[{cls.__name__}] Execute SQL: {rendered_sql}")
        try:
            bulk_resp = bkbase_query.query_sync_bulk([{"sql": rendered_sql}], debug=True)
        except APIRequestError as e:
            logger.error(f"[{cls.__name__}] Request BKBASE Error: {e}")
            raise BkbaseApiRequestError(sql=rendered_sql)

        return SmartPageExecuteResult(
            data_source_name=data_source.name,
            result=SmartPageSqlTemplateExecuteResult(
                results=bulk_resp[0].get("list", []),
                rendered_sql=rendered_sql,
            ),
        )


TConfig = TypeVar('TConfig', bound=BaseModel)
TParams = TypeVar('TParams', bound=BaseModel)
TResult = TypeVar('TResult', bound=BaseModel)


class BaseToolExecutor(abc.ABC, Generic[TConfig, TParams, TResult]):
    """工具执行器基类"""

    tool: Optional[Tool]
    config: TConfig

    def __init__(self, source: Union[Tool, Any]):
        """
        初始化执行器
        :param source: 可以是Tool对象或直接配置对象
        """

        if isinstance(source, Tool):
            self.tool = source
            self.config = self._parse_config(source.config)
        else:
            self.tool = None
            self.config = self._parse_config(source)

    @classmethod
    @abc.abstractmethod
    def _parse_config(cls, config: Any) -> TConfig:
        """
        从Tool对象解析配置
        """

        raise NotImplementedError()

    @abc.abstractmethod
    def _parse_params(self, params: dict) -> TParams:
        """
        解析输入参数
        """

        raise NotImplementedError()

    def validate_permission(self, params: TParams):
        """
        校验权限
        """

        pass

    @abc.abstractmethod
    def _execute(self, params: TParams) -> TResult:
        """
        执行工具
        """

        raise NotImplementedError()

    def execute(self, params: dict):
        params = self._parse_params(params)
        self.validate_permission(params)
        return self._execute(params)


class SqlDataSearchExecutor(
    BaseToolExecutor[SQLDataSearchConfig, DataSearchToolExecuteParams, DataSearchToolExecuteResult]
):
    """SQL数据查询执行器"""

    def __init__(self, source: Union[Tool, Any], analyzer_cls: Type[SqlQueryAnalysis]):
        super().__init__(source)
        self.analyzer = analyzer_cls(sql=self.config.sql)

    @classmethod
    def _parse_config(cls, config: dict) -> TConfig:
        return SQLDataSearchConfig.model_validate(config)

    def _parse_params(self, params):
        return DataSearchToolExecuteParams.model_validate(params)

    @staticmethod
    def _get_tool_scene_id(tool_uid: str) -> Optional[int]:
        """
        获取工具关联的场景ID
        """
        from services.web.scene.constants import BindingType
        from services.web.scene.models import ResourceBindingScene

        return (
            ResourceBindingScene.objects.filter(
                scene__is_deleted=False,
                binding__resource_type=ResourceVisibilityType.TOOL,
                binding__resource_id=tool_uid,
                binding__binding_type=BindingType.SCENE_BINDING,
            )
            .values_list("scene_id", flat=True)
            .first()
        )

    @staticmethod
    def check_table_permission(referenced_tables: List[str], tool=None) -> List[str]:
        """
        场景工具表权限过滤：根据工具所属场景的授权范围，过滤出需要进一步校验用户权限的表。
        - 场景工具（tool 不为 None）：通过 tool.uid 查找关联场景
        """
        if not referenced_tables:
            return []

        scene_id = SqlDataSearchExecutor._get_tool_scene_id(tool.uid) if tool else None

        if scene_id is not None:
            # 场景授权的表无需检查，只检查未授权的部分
            authorized = set(SceneDataFilter.get_table_ids(scene_id))
            return [t for t in referenced_tables if t not in authorized]

        return referenced_tables

    def validate_permission(self, params: DataSearchToolExecuteParams):
        """
        校验权限: 校验工具更新人 or 当前请求用户有表查询条件
        """
        user_id = self.tool.get_permission_owner() if self.tool else get_request_username()
        referenced_tables = self.analyzer.get_parsed_def().referenced_tables
        if not referenced_tables:
            return

        tables_to_check = self.check_table_permission([t.table_name for t in referenced_tables], self.tool)
        if not tables_to_check:
            return

        permissions = [
            {
                "user_id": user_id,
                "action_id": UserAuthActionEnum.RT_QUERY.value,
                "object_id": table,
            }
            for table in tables_to_check
        ]
        bulk_resp = bkbase_permissions.user_auth_batch_check({"permissions": permissions})
        for rt in bulk_resp:
            if rt.get("result"):
                continue
            raise DataSearchTablePermission(
                rt.get("user_id"),
                rt.get("object_id"),
                note=gettext("请联系场景管理员处理"),
            )

    def render_value(self, var: SQLDataSearchInputVariable, value: Any) -> Any:
        """
        渲染变量值
        """

        return SqlVariableParser(var).parse(value)

    def render_variables(self, params: DataSearchToolExecuteParams) -> Dict[str, Any]:
        """
        渲染变量
        """

        origin_variable_values = {tv.raw_name: tv.value for tv in params.tool_variables}
        rendered_variable_values = {}
        for var in self.config.input_variable:
            origin_value = origin_variable_values.get(var.raw_name, None)
            # 变量值存在进行渲染
            if origin_value is not None:
                rendered_value = self.render_value(var, origin_value)
            # 变量值不存在 or 为空校验是否必填
            elif var.required:
                raise InputVariableMissingError(var.display_name)
            # 变量值非必填且不存在默认给 None
            else:
                rendered_value = None
            rendered_variable_values[var.raw_name] = rendered_value
        return rendered_variable_values

    def _execute(self, params: DataSearchToolExecuteParams):
        """
        执行 SQL 数据查询
        """

        # 渲染变量
        variable_values_for_rendering = self.render_variables(params)
        # 生成可执行的 SQL
        limit = params.page_size
        offset = (params.page - 1) * params.page_size
        sql_result = self.analyzer.generate_sql_with_values(
            params=variable_values_for_rendering, limit=limit, offset=offset, with_count=True
        )
        logger.info(f"{[self.__class__.__name__]} Execute SQL: {sql_result}")
        executable_sql = sql_result["data"]
        count_sql = sql_result["count"]
        bulk_req_params = [
            {
                "sql": executable_sql,
            },
            {
                "sql": count_sql,
            },
        ]
        # 请求 BKBASE
        try:
            bulk_resp = bkbase_query.query_sync_bulk(bulk_req_params)
        except APIRequestError as e:
            logger.error(f"{[self.__class__.__name__]} Request BKBASE Error: {e}")
            raise BkbaseApiRequestError(sql=executable_sql)
        data_resp, count_resp = bulk_resp
        total = count_resp.get("list", [{}])[0].get("count", 0)
        return DataSearchToolExecuteResult(
            page=params.page,
            num_pages=params.page_size,
            total=total,
            results=data_resp.get("list", []),
            query_sql=executable_sql,
            count_sql=count_sql,
        )


class BkVisionExecutor(BaseToolExecutor[BkVisionConfig, None, BkVisionExecuteResult]):
    """BK Vision执行器"""

    @classmethod
    def _parse_config(cls, config: Any) -> TConfig:
        return BkVisionConfig.model_validate(config)

    def _parse_params(self, params: dict) -> TParams:
        pass

    def validate_permission(self, params=None):
        """
        校验权限: 校验工具更新人 or 当前请求用户是否有 bkvision 嵌入记录权限。
        """
        user_id = self.tool.get_permission_owner() if self.tool else get_request_username()
        share_uid = self.config.uid
        check_bkvision_share_permission(user_id, share_uid)

    def _execute(self, params=None) -> BkVisionExecuteResult:
        """
        执行 BK Vision 工具
        """

        if self.tool:
            panel = self.tool.bkvision_config.panel
        else:
            panel = Tool.fetch_tool_vision_panel(
                vision_id=self.config.uid,
                handler=VisionHandler.__name__,
            )
        return BkVisionExecuteResult(panel_id=panel.id)


class ApiToolExecutor(BaseToolExecutor[ApiToolConfig, APIToolExecuteParams, ApiToolExecuteResult]):
    """API 工具执行器"""

    SENSITIVE_LOG_FIELDS = {"app_secret", "bk_app_secret"}
    PATH_PARAM_FORBIDDEN_CHARS = ("/", "\\", "?", "#", "&", "=")
    PATH_PARAM_DOT_SEGMENTS = {".", ".."}

    @classmethod
    def _encode_path_param(cls, name: str, value: Any) -> str:
        """
        校验并编码路径参数，保证参数值作为单个路径段使用
        """
        raw_value = str(value)
        if raw_value in cls.PATH_PARAM_DOT_SEGMENTS or any(
            char in raw_value for char in cls.PATH_PARAM_FORBIDDEN_CHARS
        ):
            raise ApiToolExecuteError(
                status_code=400,
                detail=gettext("URL 路径参数“%s”包含非法字符或路径段") % name,
            )
        return quote(raw_value, safe="")

    @staticmethod
    def _validate_rendered_url(template_url: str, rendered_url: str) -> None:
        """
        校验渲染后的 URL 与模板的协议、主机及路径前缀一致
        """
        template = urlsplit(template_url)
        rendered = urlsplit(rendered_url)
        if template.scheme.lower() != rendered.scheme.lower() or template.netloc.lower() != rendered.netloc.lower():
            raise ApiToolExecuteError(
                status_code=400,
                detail=gettext("渲染后的 URL 与模板的协议或主机不一致"),
            )
        placeholder_index = template.path.find("{")
        path_prefix = template.path[:placeholder_index] if placeholder_index >= 0 else template.path
        if not rendered.path.startswith(path_prefix):
            raise ApiToolExecuteError(
                status_code=400,
                detail=gettext("渲染后的 URL 路径前缀与模板不一致"),
            )

    @classmethod
    def _parse_config(cls, config: Any) -> TConfig:
        return ApiToolConfig.model_validate(config)

    def _parse_params(self, params: dict) -> APIToolExecuteParams:
        """
        仅做结构解析，不做业务渲染
        """
        return APIToolExecuteParams.model_validate(params)

    @classmethod
    def _sanitize_log_payload(cls, payload: Any) -> Any:
        """
        日志脱敏：对字典/列表中的敏感字段做递归脱敏
        """
        if isinstance(payload, dict):
            sanitized = {}
            for key, value in payload.items():
                if key.lower() in cls.SENSITIVE_LOG_FIELDS:
                    sanitized[key] = "***"
                else:
                    sanitized[key] = cls._sanitize_log_payload(value)
            return sanitized
        if isinstance(payload, list):
            return [cls._sanitize_log_payload(item) for item in payload]
        return payload

    @staticmethod
    def _parse_pagination_value(value: Any) -> int:
        try:
            return int(value)
        except (ValueError, TypeError):
            raise InvalidVariableFormatError(var_type=FieldCategory.NUMBER_INPUT, value=value)

    def _render_pagination_request_params(self, params: APIToolExecuteParams) -> List["ApiRequestParam"]:
        """
        渲染输出分页配置派生出的请求参数

        分页参数不属于 input_variable，不参与 required 校验；前端未传或传入 None 时使用配置默认值。
        """

        output_config = self.config.output_config
        if not output_config.enable_pagination:
            return []

        tool_vars_map = {var.raw_name: var.value for var in params.tool_variables}
        request_params = []
        for pagination in output_config.pagination_config:
            page_value = tool_vars_map.get(pagination.page_param.raw_name)
            if page_value is None:
                page_value = pagination.default_page
            page_value = self._parse_pagination_value(page_value)

            page_size_value = tool_vars_map.get(pagination.page_size_param.raw_name)
            if page_size_value is None:
                page_size_value = pagination.default_page_size
            page_size_value = self._parse_pagination_value(page_size_value)

            request_params.extend(
                [
                    ApiRequestParam(
                        name=pagination.page_param.var_name,
                        value=page_value,
                        position=pagination.position,
                    ),
                    ApiRequestParam(
                        name=pagination.page_size_param.var_name,
                        value=page_size_value,
                        position=pagination.position,
                    ),
                ]
            )
        return request_params

    def _render_request_params(self, params: APIToolExecuteParams) -> List["ApiRequestParam"]:
        """
        渲染请求参数：校验、格式化、转换为请求参数

        各变量类型通过多态方法 to_request_params 自行处理转换逻辑
        """

        tool_vars_map = {var.raw_name: var.value for var in params.tool_variables}
        final_params: List[ApiRequestParam] = []

        for var_config in self.config.input_variable:
            # 1. 获取值
            value = tool_vars_map.get(var_config.raw_name)

            # 2. 校验
            if var_config.required and value is None:
                raise InputVariableMissingError(var_config.display_name)
            elif value is None:
                # 非必填且无值，不传
                continue

            # 3. 格式化值
            parsed_value = ApiVariableParser(var_config).parse(value)

            # 4. 通过多态方法转换为请求参数
            final_params.extend(var_config.to_request_params(parsed_value))

        final_params.extend(self._render_pagination_request_params(params))
        return final_params

    def _execute(self, params: APIToolExecuteParams) -> ApiToolExecuteResult:
        # 1. 渲染参数
        request_params = self._render_request_params(params)

        # 2. 分类参数
        path_params = {}
        query_params = {}
        body_params = {}

        for param in request_params:
            if param.position == ApiVariablePosition.PATH:
                path_params[param.name] = self._encode_path_param(param.name, param.value)
            elif param.position == ApiVariablePosition.QUERY:
                query_params[param.name] = param.value
            elif param.position == ApiVariablePosition.BODY:
                body_params[param.name] = param.value

        # 3. 准备 URL 和 Headers
        api_config = self.config.api_config
        try:
            url = api_config.url.format(**path_params)
        except KeyError as e:
            raise ApiToolExecuteError(status_code=400, detail=gettext("URL 路径参数缺失: %s") % e)
        self._validate_rendered_url(api_config.url, url)

        method = api_config.method.lower()
        headers = {h.key: h.value for h in api_config.headers}

        # 4. 应用认证（传入url和method，让IEOP认证自动解析host和path）
        auth_handler = AuthHandlerFactory.get_handler(api_config.auth_config, url=url, method=method)

        # 5. 根据认证类型处理参数
        # IEOPAuthHandler.apply_auth 会直接修改 body 或 query_params（添加认证参数）
        auth_handler.apply_auth(headers, body=body_params, query_params=query_params, url=url)

        # 6. 发送请求
        request_kwargs = {}
        if query_params:
            request_kwargs["params"] = query_params
        if body_params:
            request_kwargs["json"] = body_params

        try:
            # 日志脱敏
            safe_body = self._sanitize_log_payload(body_params)
            safe_query_params = self._sanitize_log_payload(query_params)
            logger.info(
                f"[{self.__class__.__name__}] Request: {method.upper()} {url}, "
                f"body={safe_body}, query_params={safe_query_params}"
            )

            response = requests.request(
                method=method,
                url=url,
                headers=headers,
                timeout=settings.API_TOOL_EXECUTE_DEFAULT_TIMEOUT,
                **request_kwargs,
            )
            try:
                parsed_result = response.json()
                return ApiToolExecuteResult(
                    status_code=response.status_code,
                    result=parsed_result,
                    err_type=ApiToolErrorType.NONE,
                    message="",
                )
            except ValueError:
                return ApiToolExecuteResult(
                    status_code=response.status_code,
                    result=None,
                    err_type=ApiToolErrorType.NON_JSON_RESPONSE,
                    message=(
                        response.text[: settings.API_TOOL_EXECUTE_DEFAULT_MAX_RETURN_CHAR] if response.text else ""
                    ),
                )
        except requests.RequestException as e:
            return ApiToolExecuteResult(
                status_code=500,
                result=None,
                err_type=ApiToolErrorType.REQUEST_ERROR,
                message=str(e),
            )
        except ApiToolExecuteError:
            raise
        except Exception as e:  # NOCC:broad-except(需要处理所有错误)
            logger.error(f"[{self.__class__.__name__}] Request Failed: {e}", exc_info=True)
            raise ApiToolExecuteError(status_code=500, detail=gettext("请求异常，请联系系统管理员"))


class SmartPageExecutor(BaseToolExecutor[SmartPageToolConfig, SmartPageExecuteParams, SmartPageExecuteResult]):
    """智能页面执行器"""

    DATA_SOURCE_EXECUTOR_MAPPING: Dict[str, Type[BaseSmartPageDataSourceExecutor]] = {
        SmartPageDataSourceTypeEnum.SQL_TEMPLATE.value: SmartPageSqlTemplateExecutor,
    }

    @classmethod
    def _parse_config(cls, config: Any) -> SmartPageToolConfig:
        return SmartPageToolConfig.model_validate(config)

    def _parse_params(self, params: dict) -> SmartPageExecuteParams:
        return SmartPageExecuteParams.model_validate(params)

    @classmethod
    def register_data_source_executor(
        cls,
        data_source_type: SmartPageDataSourceTypeEnum,
        executor_cls: Type[BaseSmartPageDataSourceExecutor],
    ):
        """注册数据源类型到执行器的映射。"""
        cls.DATA_SOURCE_EXECUTOR_MAPPING[str(data_source_type)] = executor_cls

    @classmethod
    def get_data_source_executor(
        cls,
        data_source_type: SmartPageDataSourceTypeEnum,
    ) -> Type[BaseSmartPageDataSourceExecutor]:
        """根据数据源类型获取对应执行器。"""
        executor_cls = cls.DATA_SOURCE_EXECUTOR_MAPPING.get(str(data_source_type))
        if not executor_cls:
            raise SmartPageDataSourceTypeNotSupport(str(data_source_type))
        return executor_cls

    def _execute(self, params: SmartPageExecuteParams) -> SmartPageExecuteResult:
        """按数据源名定位类型，再分发给对应的数据源执行器。"""
        data_source = next(
            (item for item in self.config.data_sources if item.name == params.data_source_name),
            None,
        )
        if data_source is None:
            raise SmartPageDataSourceNotFound(params.data_source_name)

        data_source_executor = self.get_data_source_executor(data_source.data_source_type)
        return data_source_executor.execute(executor=self, data_source=data_source, params=params)


class ToolExecutorFactory:
    """工具执行器工厂"""

    def __init__(self, sql_analyzer_cls: Type[SqlQueryAnalysis]):
        self.sql_analyzer_cls = sql_analyzer_cls

    def create_from_tool(self, tool: Tool) -> BaseToolExecutor:
        """从Tool对象创建执行器"""
        if tool.tool_type == ToolTypeEnum.DATA_SEARCH.value:
            if tool.data_search_config.data_search_config_type == DataSearchConfigTypeEnum.SQL.value:
                return SqlDataSearchExecutor(tool, analyzer_cls=self.sql_analyzer_cls)
        elif tool.tool_type == ToolTypeEnum.BK_VISION.value:
            return BkVisionExecutor(tool)
        elif tool.tool_type == ToolTypeEnum.API.value:
            return ApiToolExecutor(tool)
        elif tool.tool_type == ToolTypeEnum.SMART_PAGE.value:
            return SmartPageExecutor(tool)
        # 其他数据查询类型...
        raise ToolTypeNotSupport()

    def create_from_config(
        self,
        tool_type: str,
        config: dict,
        data_search_config_type: DataSearchConfigTypeEnum = DataSearchConfigTypeEnum.SQL.value,
    ) -> BaseToolExecutor:
        """
        从配置创建执行器 (用于调试)
        """
        if (
            tool_type == ToolTypeEnum.DATA_SEARCH.value
            and data_search_config_type == DataSearchConfigTypeEnum.SQL.value
        ):
            return SqlDataSearchExecutor(config, analyzer_cls=self.sql_analyzer_cls)
        elif tool_type == ToolTypeEnum.API.value:
            return ApiToolExecutor(config)
        # BkVision / SmartPage 不支持调试执行
        raise ToolTypeNotSupport()
