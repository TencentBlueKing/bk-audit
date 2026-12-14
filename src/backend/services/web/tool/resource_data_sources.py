"""工具共享来源目录和候选查询入口。"""

from copy import deepcopy

from django.utils.translation import gettext, gettext_lazy
from pydantic import ValidationError

from core.models import get_request_username
from services.web.common.caller_permission import (
    CurrentType,
    assert_caller_context_permission,
)
from services.web.common.constants import BindingResourceType
from services.web.common.scope_permission import ScopePermission
from services.web.scene.constants import PanelStatus
from services.web.tool.constants import SmartPageToolConfig, ToolTypeEnum
from services.web.tool.data_sources import ToolDataSources, tool_request_scope
from services.web.tool.exceptions import (
    InputVariableDataSourceNotConfiguredError,
    InputVariableNotFoundError,
    SmartPageDataSourceNotFound,
    ToolDoesNotExist,
)
from services.web.tool.executor.model import SmartPageExecuteParams
from services.web.tool.executor.tool import SmartPageSqlTemplateExecutor
from services.web.tool.models import Tool
from services.web.tool.permissions import (
    require_debug_tool_scope,
    require_tool_management_scope,
)
from services.web.tool.serializer_data_sources import (
    ToolDataSourceListItemSerializer,
    ToolDataSourceListRequestSerializer,
    ToolDataSourceQueryRequestSerializer,
    ToolDataSourceQueryResponseSerializer,
)
from services.web.tool.serializers import (
    GetToolInputVariableCandidatesRequestSerializer,
)

from .resource_base import ToolBase, _ToolExecutionContractResource


class GetToolInputVariableCandidates(ToolBase):
    """获取工具输入变量的候选项

    用户画像工具：根据 input_variable.data_source 引用的数据源（SQL 模板类型）查询 BkBase，
    返回候选项列表。支持平台级和场景级 smart_page 工具，不限 binding_type
    """

    name = gettext_lazy("获取工具输入变量候选项")
    RequestSerializer = GetToolInputVariableCandidatesRequestSerializer

    def validate_response_data(self, response_data):
        return response_data

    def perform_request(self, validated_request_data):
        uid = validated_request_data["uid"]
        raw_name = validated_request_data["raw_name"]

        # 用户画像候选支持风险下钻，资源入口需复核调用方能否访问当前工具。
        check_request_data = deepcopy(validated_request_data)
        check_request_data["current_type"] = CurrentType.TOOL.value
        check_request_data["current_object_id"] = uid
        check_request_data["tool_variables"] = []
        assert_caller_context_permission(check_request_data, get_request_username(), f"工具:{uid}")

        # 查找工具
        tool = Tool.last_version_tool(uid=uid)
        if not tool:
            raise ToolDoesNotExist()

        # 仅对智能页面工具（用户画像工具）生效
        if tool.tool_type != ToolTypeEnum.SMART_PAGE.value:
            raise ToolDoesNotExist(message=gettext("工具 %s 非智能页面工具，不支持获取输入变量候选项") % uid)

        # 解析工具配置
        try:
            config = SmartPageToolConfig.model_validate(tool.config or {})
        except ValidationError as e:
            errors = e.errors()
            detail = "; ".join("{}: {}".format(".".join(str(loc) for loc in err["loc"]), err["msg"]) for err in errors)
            raise ToolDoesNotExist(message=gettext("工具 %s 配置不合法: %s") % (uid, detail))

        # 定位输入变量
        var_config = next((v for v in config.input_variable if v.raw_name == raw_name), None)
        if var_config is None:
            raise InputVariableNotFoundError(raw_name)

        if not var_config.data_source:
            raise InputVariableDataSourceNotConfiguredError(raw_name)

        # 定位该输入变量引用的数据源（同一工具下可有多个不同的 data_source）
        data_source = next((ds for ds in config.data_sources if ds.name == var_config.data_source), None)
        if not data_source:
            raise SmartPageDataSourceNotFound(var_config.data_source)

        # 通过 SmartPageSqlTemplateExecutor 执行 SQL 查询
        execute_params = SmartPageExecuteParams(
            data_source_name=data_source.name,
            params={},
        )
        result = SmartPageSqlTemplateExecutor.execute(
            executor=None,
            data_source=data_source,
            params=execute_params,
        )

        return result.result.results


class ListToolDataSources(_ToolExecutionContractResource):
    """List enabled candidate sources available in the management scope."""

    name = gettext_lazy("查询工具候选数据源目录")
    RequestSerializer = ToolDataSourceListRequestSerializer
    ResponseSerializer = ToolDataSourceListItemSerializer
    many_response_data = True

    def perform_request(self, validated_request_data):
        username = get_request_username()
        scope = tool_request_scope(validated_request_data)
        require_tool_management_scope(username, scope.scope_type if scope else None, scope.scope_id if scope else None)
        sources = ToolDataSources.for_management(validated_request_data["namespace"], scope).list_sources()
        return [
            {"uid": source.uid, "name": source.name, "parameter_schema": source.parameter_schema} for source in sources
        ]


class QueryToolDataSource(_ToolExecutionContractResource):
    """Resolve a saved tool field or an authorized draft's candidate source."""

    name = gettext_lazy("查询工具字段候选")
    RequestSerializer = ToolDataSourceQueryRequestSerializer
    ResponseSerializer = ToolDataSourceQueryResponseSerializer

    def perform_request(self, validated_request_data):
        username = get_request_username()
        scope = tool_request_scope(validated_request_data)
        namespace = validated_request_data["namespace"]
        values = validated_request_data["params"]
        uid = validated_request_data.get("uid")
        if uid:
            tool = Tool.last_version_tool(uid)
            if not tool or tool.namespace != namespace or tool.tool_type != ToolTypeEnum.API:
                raise ToolDoesNotExist()
            raw_name = validated_request_data["raw_name"]
            permission = ScopePermission(username)
            if tool.status == PanelStatus.PUBLISHED and permission.check_resource_permission(
                BindingResourceType.TOOL, uid, scope=scope, raise_exception=False
            ):
                items = ToolDataSources.for_consumer(namespace, scope, permission).query_field(tool, raw_name, values)
            else:
                require_debug_tool_scope(
                    username, tool, scope.scope_type if scope else None, scope.scope_id if scope else None
                )
                items = ToolDataSources.for_management(namespace, scope).query_field(tool, raw_name, values)
        else:
            require_tool_management_scope(
                username, scope.scope_type if scope else None, scope.scope_id if scope else None
            )
            items = ToolDataSources.for_management(namespace, scope).query_draft(
                validated_request_data["data_source_uid"], values
            )
        return {"items": items}
