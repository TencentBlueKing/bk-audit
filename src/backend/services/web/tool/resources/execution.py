"""工具正式执行与 API 工具试调入口。"""

import traceback
from copy import deepcopy

from blueapps.utils.logger import logger
from blueapps.utils.request_provider import get_local_request
from django.utils.translation import gettext, gettext_lazy
from pydantic import ValidationError as PydanticValidationError

from core.exceptions import ValidationError as RequestValidationError
from core.models import get_request_username
from core.sql.parser.praser import SqlQueryAnalysis
from services.web.common.caller_permission import (
    CurrentType,
    assert_caller_context_permission,
)
from services.web.common.constants import BindingResourceType
from services.web.common.scope_permission import ScopePermission
from services.web.scene.constants import ResourceVisibilityType
from services.web.tool.async_execution import execute_api_tool, execute_debug_trial
from services.web.tool.constants import (
    ApiDebugStage,
    ApiFieldCategory,
    ToolExecutionSource,
    ToolTypeEnum,
    api_input_is_empty,
    api_tool_has_dynamic_fields,
)
from services.web.tool.data_sources import ToolDataSources, tool_request_scope
from services.web.tool.exceptions import ToolDoesNotExist, ToolExecutionUnavailable
from services.web.tool.executor.model import APIToolExecuteParams
from services.web.tool.executor.tool import ToolExecutorFactory
from services.web.tool.models import Tool
from services.web.tool.permissions import (
    ToolInputPermissionMixin,
    require_tool_management_scope,
)
from services.web.tool.protocol import ExecutionProtocol
from services.web.tool.serializers.execution import (
    ExecuteToolReqSerializer,
    ExecuteToolRespSerializer,
    ToolExecuteDebugResponseSerializer,
    ToolExecuteDebugSerializer,
    WebExecuteToolRequestSerializer,
    WebExecuteToolResponseSerializer,
)
from services.web.tool.tool import recent_tool_usage_manager

from .base import (
    EXECUTION_ERRORS,
    FORM_INPUT_GUIDE,
    SINGLE_PERSON_GUIDE,
    UPSTREAM_GUIDE,
    ToolBase,
)


def _api_params(params):
    """扩展执行先校验结构，候选、历史和请求渲染复用同一份输入。"""
    try:
        return APIToolExecuteParams.model_validate(params)
    except PydanticValidationError as exc:
        location = ".".join(map(str, exc.errors(include_input=False)[0]["loc"]))
        raise RequestValidationError(gettext("参数 params.%(field)s 格式错误或缺失") % {"field": location}) from None


class ExecuteTool(ToolInputPermissionMixin, ToolBase):
    """
    工具执行

    通用变量输入格式说明：
    1. input（输入框）
        ```json
            {
                "raw_name": "string",
                "value": "admin"
            }
        ```
    2. number_input（数字输入框）
        ```json
            {
                "raw_name": "number",
                "value": 123
            }
        ```
    3. time_select（时间选择器）
        ```json
            {
                "raw_name": "datetime",
                "value": "2023-01-01 12:00:00" // 默认+8时间，实际 SQL 中会转为毫秒时间戳
            }
        ```
    4. person_select（人员选择器，支持多选）
        多值传递采用列表
        ```json
            {
                "raw_name": "usernames",
                "value": ["user1", "user2"]
            }
        ```
        单值也可以直接传递
        ```json
            {
                "raw_name": "usernames",
                "value": "user1" // 单个值会自动转为列表 ["user1"]
            }
        ```
        注意：对于 tool_type 为 api 的工具，人员选择器的值会转换为逗号拼接的字符串传递给三方接口
        （例如：["user1", "user2"] 会转为 "user1,user2"）
    5. single_person_select（单选人员选择器）
        默认值、候选依赖和执行值统一使用单个 RTX 字符串，避免候选查询与上游执行对应不同人员。
        不接受单元素数组或逗号分隔的多人值。
        ```json
            {"raw_name": "rtx", "value": "alice"}
        ```
    6. time_range_select（时间范围选择器）
        ```json
            {
                "raw_name": "datetime_range",
                "value": ["2023-01-01 12:00:00", "2023-01-31 12:00:00"]
            }
        ```
    7. multiselect（下拉列表）
        ```json
            {
                "raw_name": "multiselect",
                "value": ["option1", "option2"]
            }
        ```

    重要提示：
    - 对于非必填变量，如果用户未输入值，前端应传入 `value: null`（或 JSON 中的 `null`）来表示用户未输入
    - 后台会忽略 `value` 为 `null` 的非必填变量，不会进行变量替换或校验
    - 必填变量必须提供有效的值，不能为 `null`

    1. tool_type 为 data_search
        params:
        ```json
        {
            "uid": "sql_tool_123",
            "params": {
                "tool_variables": [
                    {
                        "raw_name": "username",
                        "value": "admin"
                    }
                ],
                "page": 1,
                "page_size": 100
            }
        }
        ```
        response:
        ```json
        {
            "data": {
                "query_sql": "SELECT * FROM mocked_table",
                "count_sql": "SELECT COUNT(*) FROM mocked_table",
                "results": [
                    {
                        "field1": "value1"
                    },
                    {
                        "field2": "value2"
                    }
                ],
                "total": 2,
                "num_pages": 100,
                "page": 1
            },
            "tool_type": "data_search"
        }
        ```

    2. tool_type 为 api
        params:
        ```json
        {
            "uid": "api_tool_123",
            "params": {
                "tool_variables": [
                    {"raw_name": "path_id", "value": 123, "position": "path"},
                    {"raw_name": "query_param", "value": "test", "position": "query"}
                ]
            }
        }
        ```
        response:
        ```json
        {
            "data": {
                "status_code": 200,
                "result": {
                    "key": "value"
                }
            },
            "tool_type": "api"
        }
        ```

    3. tool_type 为 bk_vision
        params:
        ```json
        {
            "uid": "vision_tool_123",
            "params": {}
        }
        ```
        response:
        ```json
        {
            "data": {
                "panel_id": "panel_123"
            },
            "tool_type": "bk_vision"
        }
        ```

    4. 风险下钻上下文（仅风险策略字段下钻时使用）
        - 普通工具执行仅传 `uid` 和 `params`，不得传 `caller_resource_*`、`drill_field`、
          `event_start_time`、`event_end_time`。
        - 仅当 `uid` 来自当前风险的策略字段 `drill_config.tool.uid` 时，才传完整的风险下钻上下文：
        ```json
        {
            "uid": "risk_drill_tool_123",
            "params": {
                "tool_variables": [
                    {"raw_name": "username", "value": "admin"}
                ]
            },
            "caller_resource_type": "risk",
            "caller_resource_id": "R123",
            "drill_field": "operator",
            "event_start_time": "2026-07-28 00:00:00",
            "event_end_time": "2026-07-29 00:00:00"
        }
        ```
        - `drill_field` 使用该 `drill_config` 所属字段的 `field_name`；变量值按照对应 `drill_config.config`
          组装，时间范围使用风险详情中的 `event_time`、`event_end_time`。
    """

    name = gettext_lazy("工具执行")
    RequestSerializer = ExecuteToolReqSerializer
    ResponseSerializer = ExecuteToolRespSerializer
    # 广场执行参与最近使用排序；子类（MCP）覆写为 False 仅记录不排序
    usage_for_square = True

    def _check_execution_available(self, tool, request_data):
        protocol = ExecutionProtocol.resolve(tool.tool_type, tool.config)
        if protocol != ExecutionProtocol.LEGACY_SYNC:
            raise ToolExecutionUnavailable()
        return protocol, None

    def _validate_default_value_permissions(self, tool, params, username):
        config = tool.config or {}
        if not config.get("default_value_overrides"):
            return
        tool_variables = params.get("tool_variables", [])
        if tool.tool_type == ToolTypeEnum.API and api_tool_has_dynamic_fields(config):
            # 选中动态字段后，执行会用缺省值重查候选。省略绑定的隐藏条件与显式清空应遵守相同权限。
            values = {item["raw_name"]: item["value"] for item in tool_variables}
            dependencies = set()
            for field in config["input_variable"]:
                if field.get("field_category") == ApiFieldCategory.DYNAMIC_SELECT and not api_input_is_empty(
                    ApiFieldCategory.DYNAMIC_SELECT, values.get(field["raw_name"])
                ):
                    dependencies.update(field["data_source"].get("param_bindings", {}).values())
            tool_variables = tool_variables + [
                {"raw_name": name, "value": None} for name in dependencies - values.keys()
            ]
        output = config.get("output_config") or {}
        if tool.tool_type == ToolTypeEnum.API and output.get("enable_pagination"):
            # Page controls are declared separately and validated by the API executor.
            page_names = {
                item[key]["raw_name"]
                for item in output.get("pagination_config", [])
                for key in ("page_param", "page_size_param")
            }
            page_names.difference_update(variable.get("raw_name") for variable in config.get("input_variable", []))
            tool_variables = [variable for variable in tool_variables if variable.get("raw_name") not in page_names]

        self._validate_input_defaults(tool, tool_variables, username)

    def _validate_usage_limits(self, tool, params, username):
        """校验执行时的账号类型使用限制（用户权限维度）

        规则：
        1. 工具未配置 usage_limits：跳过（全部可用）。
        2. 用户可访问范围内存在未配置限制的场景/系统：跳过（全部可用）。
        3. 用户可访问范围内所有场景/系统都配置了限制：
           - 非空列表：实际使用的账号类型必须 ⊆ 允许集合，越界则抛权限异常。
        """
        from core.exceptions import ValidationError as BusinessValidationError
        from services.web.common.default_value_validator import DefaultValueValidator
        from services.web.tool.constants import PROFILE_ACCOUNT_TYPES

        config = tool.config or {}
        usage_limits = config.get("usage_limits", {})
        if not usage_limits:
            return

        # 1. 推导用户可访问的场景/系统集合（用户权限 ∩ 工具可见范围）
        user_allowed_scene_ids, user_allowed_system_ids = self._get_user_allowed_scopes(username)
        validator = DefaultValueValidator()
        accessible_scenes, accessible_systems = validator.get_accessible_scopes(
            resource_type=ResourceVisibilityType.TOOL,
            resource_id=tool.uid,
            user_allowed_scene_ids=set(user_allowed_scene_ids),
            user_allowed_system_ids=set(user_allowed_system_ids),
        )

        # 2. 收集可访问范围内允许的账号类型（并集）
        # 配置了限制的场景用限制值，未配置限制的场景用全集，最后取并集
        scenes_limits = usage_limits.get("scenes", {})
        systems_limits = usage_limits.get("systems", {})
        allowed_account_types = set()
        has_unlimited_scope = False  # 是否存在未配置限制的场景/系统

        for scene_id in accessible_scenes:
            limit = scenes_limits.get(str(scene_id), {})
            account_type = limit.get("account_type")
            if account_type is not None:
                # 配置了限制，用限制值
                allowed_account_types.update(account_type)
            else:
                # 未配置限制，该场景全部可用
                has_unlimited_scope = True

        for system_id in accessible_systems:
            limit = systems_limits.get(system_id, {})
            account_type = limit.get("account_type")
            if account_type is not None:
                # 配置了限制，用限制值
                allowed_account_types.update(account_type)
            else:
                # 未配置限制，该系统全部可用
                has_unlimited_scope = True

        # 3. 存在未配置限制的场景/系统，全部可用，跳过校验
        if has_unlimited_scope:
            return

        # 4. 识别本次执行实际使用的账号类型（value 即 SQL 模板参数 key）
        smart_params = params.get("params", {}) or {}
        used_account_types = {
            account_type
            for account_type in PROFILE_ACCOUNT_TYPES
            if smart_params.get(account_type) not in (None, "", [])
        }

        # 5. 校验
        illegal_account_types = used_account_types - allowed_account_types
        if illegal_account_types:
            raise BusinessValidationError(
                message=gettext("当前用户无权使用账号类型: %s") % ", ".join(sorted(illegal_account_types)),
            )

    def perform_request(self, validated_request_data):
        """
        1. 获取工具
        2. 执行工具
        """

        uid = validated_request_data["uid"]
        params = validated_request_data["params"]
        tool: Tool = Tool.last_version_tool(uid=uid)
        if not tool:
            raise ToolDoesNotExist()

        # 特殊权限分支：当来自调用方上下文（目前支持 risk）时，校验其权限，命中则跳过原有工具权限校验
        check_request_data = deepcopy(validated_request_data)
        check_request_data["current_type"] = CurrentType.TOOL.value
        check_request_data["current_object_id"] = uid
        check_request_data["tool_variables"] = params.get("tool_variables", [])
        assert_caller_context_permission(check_request_data, get_request_username(), f"工具:{uid}")
        protocol, scope = self._check_execution_available(tool, validated_request_data)

        # smart_page 工具参数结构适配:
        #   原始格式: {"data_source_name": "xxx", "params": {"game_ids": ["100","200"], "operator": "admin"}}
        #   转换为:   {"tool_variables": [{"raw_name": "game_ids", "value": ["100","200"]}, ...]}
        # 这样可以复用统一的 _validate_default_value_permissions 校验逻辑
        if tool.tool_type == ToolTypeEnum.SMART_PAGE.value:
            smart_params = params.get("params", {})
            # 只校验在 input_variable 中声明的参数，SQL 模板参数不需要校验
            config = tool.config or {}
            input_var_names = {v.get("raw_name") for v in config.get("input_variable", []) if v.get("raw_name")}
            equivalent_tool_variables = [
                {"raw_name": k, "value": v} for k, v in smart_params.items() if k in input_var_names
            ]
            params_for_validation = {"tool_variables": equivalent_tool_variables}
        else:
            params_for_validation = params

        if protocol != ExecutionProtocol.LEGACY_SYNC:
            params = _api_params(params)

        # 校验默认值的权限
        self._validate_default_value_permissions(tool, params_for_validation, get_request_username())

        # 校验账号类型使用限制（仅 smart_page 工具）
        if tool.tool_type == ToolTypeEnum.SMART_PAGE.value:
            self._validate_usage_limits(tool, params, get_request_username())

        current_user = get_request_username()
        try:
            # 广场执行参与排序；风险下钻/MCP/接口记录但不参与广场排序
            for_square = self.usage_for_square and not validated_request_data.get("caller_resource_type")
            recent_tool_usage_manager.record_usage(current_user, uid, for_square=for_square)
        except Exception as e:  # NOCC:broad-except(需要处理所有错误)
            logger.error(
                f"[record_tool_usage] Uid:{uid}; Current User:{current_user}; "
                f"Err: {e}; Detail: {traceback.format_exc()}"
            )
        data = self._execute_tool(tool, params, validated_request_data, current_user, protocol, scope)
        return {"data": data, "tool_type": tool.tool_type}

    def _execute_tool(self, tool, params, request_data, username, protocol, scope):
        executor = ToolExecutorFactory(sql_analyzer_cls=SqlQueryAnalysis).create_from_tool(tool)
        return executor.execute(params).model_dump()


class WebExecuteTool(ExecuteTool):
    """保留同步调用，同时声明 Web 执行扩展协议。"""

    openapi_summary = "执行工具（同步或异步）"
    openapi_description = (
        "广场扩展执行在请求体顶层传 scope_type，具体场景或系统还须传 scope_id。仅在页面 URL 携带范围无效。"
        "同步保留原结果。异步返回审计侧 execution_id、业务状态和即时失败说明 message。"
        "HTTP 200 不表示任务完成。用原 ID 查询执行详情，不因提交结果未知而自动重发。"
        f"成功后按 attachments 逐个预览或下载文件。{FORM_INPUT_GUIDE}{SINGLE_PERSON_GUIDE}"
        f"{UPSTREAM_GUIDE}"
    )
    openapi_errors = EXECUTION_ERRORS

    RequestSerializer = WebExecuteToolRequestSerializer
    support_data_collect = False
    ResponseSerializer = WebExecuteToolResponseSerializer

    def _check_execution_available(self, tool, request_data):
        if request_data.get("caller_resource_type"):
            return super()._check_execution_available(tool, request_data)
        scope = tool_request_scope(request_data)
        protocol = ExecutionProtocol.resolve(
            tool.tool_type, tool.config, extended=scope is not None or "record_history" in request_data
        )
        if scope or protocol != ExecutionProtocol.LEGACY_SYNC:
            if request_data.get("namespace", tool.namespace) != tool.namespace:
                raise ToolDoesNotExist()
            if not scope:
                raise RequestValidationError(gettext("API 工具扩展执行必须指定当前范围"))
            ScopePermission(get_request_username()).check_resource_permission(
                BindingResourceType.TOOL, tool.uid, scope=scope
            )
        return protocol, scope

    def _execute_tool(self, tool, params, request_data, username, protocol, scope):
        if protocol == ExecutionProtocol.LEGACY_SYNC:
            # 旧同步和风险下钻沿用原入口及响应，扩展执行由已校验的范围进入。
            return super()._execute_tool(tool, params, request_data, username, protocol, scope)
        try:
            executor = ToolExecutorFactory(sql_analyzer_cls=SqlQueryAnalysis).create_from_tool(tool)
        except PydanticValidationError:
            # 旧配置可能存在目标参数冲突，拒绝执行且不在错误中回显配置和凭据。
            raise RequestValidationError(gettext("API 工具配置无效，请联系管理员检查请求参数映射")) from None
        if api_tool_has_dynamic_fields(tool.config):
            ToolDataSources.for_consumer(tool.namespace, scope, ScopePermission(username)).validate_execution(
                executor.config, params.tool_variables, tool_uid=tool.uid
            )
        return execute_api_tool(
            executor,
            params,
            namespace=tool.namespace,
            tool_uid=tool.uid,
            username=username,
            scope=scope,
            source=ToolExecutionSource.SQUARE,
            record_history=bool(request_data.get("record_history")),
            protocol=protocol,
        )


class MCPExecuteTool(ExecuteTool):
    """用户态 MCP 工具执行，移除结果中的 SQL 执行实现细节。"""

    name = gettext_lazy("工具执行(MCP)")
    usage_for_square = False

    def perform_request(self, validated_request_data):
        response_data = super().perform_request(validated_request_data)
        result = response_data.get("data") or {}
        if response_data["tool_type"] == ToolTypeEnum.DATA_SEARCH.value:
            result.pop("query_sql", None)
            result.pop("count_sql", None)
        if response_data["tool_type"] == ToolTypeEnum.SMART_PAGE.value:
            nested_result = result.get("result")
            if isinstance(nested_result, dict):
                nested_result.pop("rendered_sql", None)
        return response_data


class ExecuteToolAPIGW(ExecuteTool):
    """
    工具执行(APIGW)，应用身份校验由 ViewSet 统一处理。
    """

    def perform_request(self, validated_request_data):
        uid = validated_request_data["uid"]
        params = validated_request_data["params"]
        tool: Tool = Tool.last_version_tool(uid=uid)
        if not tool:
            raise ToolDoesNotExist()
        self._check_execution_available(tool, validated_request_data)

        user = getattr(get_local_request(), "user", None)
        current_user = ""
        if getattr(user, "is_authenticated", False):
            current_user = getattr(user, "username", "") or ""
        try:
            recent_tool_usage_manager.record_usage(current_user, uid, for_square=False)
        except Exception as e:  # NOCC:broad-except(需要处理所有错误)
            logger.error(
                f"[record_tool_usage] Uid:{uid}; Current User:{current_user}; "
                f"Err: {e}; Detail: {traceback.format_exc()}"
            )
        executor = ToolExecutorFactory(sql_analyzer_cls=SqlQueryAnalysis).create_from_tool(tool)

        data = executor.execute(params).model_dump()
        return {"data": data, "tool_type": tool.tool_type}


class ToolExecuteDebug(ToolBase):
    """
    工具执行调试

    允许用户在不保存工具的情况下基于配置直接调试执行。
    请求参数：
    - tool_type：工具类型（目前支持 data_search/sql、api）
    - config：与工具保存时一致的配置
    - params：与正式执行时一致的入参
    submit 和 poll 返回一次试调样例，full 通过正式执行链路保存结果。
    """

    openapi_summary = "调试 API 工具"
    openapi_description = (
        "管理页显式传 params.debug_stage，编辑时传 uid。场景管理传顶层 scene_id，平台管理省略，不使用浏览范围。"
        "提交试调、轮询试调各发一次请求且不记历史。轮询试调用 poll_params 数组按 position 和 name 各填写一次。"
        "IEOP 认证的 GET 提交和轮询地址不能自带 app_code、app_secret 或 operator 查询参数。"
        "完整调试复用执行协议并记录结果。同步完整调试返回 execution_id 时，通过执行详情的 status 和 message 判断最终结果。"
        f"{FORM_INPUT_GUIDE}{SINGLE_PERSON_GUIDE}"
        f"{UPSTREAM_GUIDE}"
    )
    openapi_errors = EXECUTION_ERRORS

    name = gettext_lazy("工具执行调试")
    support_data_collect = False
    RequestSerializer = ToolExecuteDebugSerializer
    ResponseSerializer = ToolExecuteDebugResponseSerializer

    def perform_request(self, validated_request_data):
        tool_type = validated_request_data["tool_type"]
        config = validated_request_data["config"]
        params = dict(validated_request_data["params"])
        protocol = ExecutionProtocol.for_debug(validated_request_data)
        stage = params.pop("debug_stage", ApiDebugStage.FULL) if tool_type == ToolTypeEnum.API else ApiDebugStage.FULL
        scope = None
        namespace = validated_request_data.get("namespace", "default")
        username = get_request_username()
        uid = validated_request_data.get("uid")
        extended = protocol != ExecutionProtocol.LEGACY_SYNC
        tool = None
        if uid:
            tool = Tool.last_version_tool(uid)
            if not tool or tool.namespace != namespace or tool_type != tool.tool_type:
                raise ToolDoesNotExist()
        if uid or extended or "scene_id" in validated_request_data:
            scope = require_tool_management_scope(username, validated_request_data.get("scene_id"), tool=tool)

        if extended and stage != ApiDebugStage.POLL:
            params = _api_params(params)
            if api_tool_has_dynamic_fields(config):
                ToolDataSources.for_management(namespace, scope).validate_execution(config, params.tool_variables, uid)
        if protocol == ExecutionProtocol.TRIAL:
            return {"data": execute_debug_trial(config, params, stage, username), "tool_type": tool_type}

        executor = ToolExecutorFactory(sql_analyzer_cls=SqlQueryAnalysis).create_from_config(
            tool_type=tool_type, config=config
        )
        if not extended:
            return {"data": executor.execute(params).model_dump(), "tool_type": tool_type}
        data = execute_api_tool(
            executor,
            params,
            namespace=namespace,
            tool_uid=uid,
            username=username,
            scope=scope,
            source=ToolExecutionSource.DEBUG,
            record_history=True,
            protocol=protocol,
        )
        return {"data": data, "tool_type": tool_type}
