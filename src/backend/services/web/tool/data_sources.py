"""API 工具共享数据源的候选查询与选中值校验。"""
import json
import math
from collections.abc import Iterable
from typing import Any, Self
from uuid import UUID

import sqlglot
from bk_resource.exceptions import APIRequestError
from django.conf import settings
from django.utils.translation import gettext
from pydantic import ValidationError as PydanticValidationError
from sqlglot import exp

from apps.permission.handlers.actions import ActionEnum
from core.exceptions import ValidationError
from services.web.bkbase import query as bkbase_query
from services.web.common.constants import BindingResourceType
from services.web.common.scope_permission import ScopeContext, ScopePermission
from services.web.scene.constants import BindingType, VisibilityScope
from services.web.scene.filters import BindingMetadataHelper
from services.web.scene.models import ResourceBinding
from services.web.tool.constants import (
    ApiDynamicSelectInputVariable,
    ApiFieldCategory,
    ApiToolRequestConfig,
    FieldCategory,
    api_input_is_empty,
    dynamic_input_names,
    normalize_person_list,
    normalize_single_person,
)
from services.web.tool.exceptions import (
    SmartPageBindParamMissingError,
    SmartPageSqlTemplateRenderError,
    ToolDataSourceDoesNotExist,
)
from services.web.tool.executor.model import ToolVariable
from services.web.tool.executor.smart_page import render_sql_template
from services.web.tool.models import Tool, ToolDataSource
from services.web.tool.permissions import (
    ToolInputPermissionMixin,
    active_tool_scope_scenes,
    get_binding_visible_scenes,
    get_resource_visible_scenes,
)
from services.web.tool.serializers.data_sources import ToolDataSourceParameterSerializer


def tool_request_scope(request_data: dict) -> ScopeContext | None:
    """从接口已校验的入参取得范围，执行和候选查询沿用同一范围语义。"""
    scope_type = request_data.get("scope_type")
    return ScopeContext(scope_type, request_data.get("scope_id")) if scope_type else None


def _field_error(field: str, message: str) -> ValidationError:
    return ValidationError(gettext("字段 %(field)s：%(message)s") % {"field": field, "message": message})


def _is_candidate_value(value: Any) -> bool:
    if isinstance(value, str):
        return bool(value.strip())
    return type(value) in (int, bool) or (isinstance(value, float) and math.isfinite(value))


def _category(parameter: dict) -> str:
    """类型由来源组件决定，旧配置中的 value_type 仅用于回显。"""
    source = parameter["source"]
    return ApiFieldCategory.DYNAMIC_SELECT if source["kind"] == "platform" else source["field_category"]


def _is_multiple(parameter: dict) -> bool:
    category = _category(parameter)
    return category == FieldCategory.MULTISELECT or (
        category == FieldCategory.PERSON_SELECT and parameter["source"].get("multiple", False)
    )


def _sample_value(parameter: dict) -> Any:
    """Admin 只试渲染模板。平台父选项的真实类型在查询时由候选决定。"""
    category = _category(parameter)
    if category == FieldCategory.TIME_RANGE_SELECT:
        return [1700000000000, 1700000000001]
    if category == FieldCategory.TIME_SELECT:
        return 1700000000000
    if category == FieldCategory.NUMBER_INPUT:
        return 1
    return ["1", "2"] if _is_multiple(parameter) else "1"


def render_candidate_sql(template: str, params: dict, field: str) -> str:
    """候选配置保存和执行共用模板与只读检查。"""
    try:
        sql = render_sql_template(template, params, quote_scalar_strings=True, enable_date_format=True)
        statements = [statement for statement in sqlglot.parse(sql, read="hive") if statement is not None]
    except (SmartPageBindParamMissingError, SmartPageSqlTemplateRenderError, sqlglot.errors.SqlglotError):
        raise _field_error(field, gettext("候选查询配置无效，请联系管理员")) from None
    if (
        len(statements) != 1
        or not isinstance(statements[0], (exp.Select, exp.SetOperation))
        or statements[0].find(exp.DML, exp.DDL, exp.Command, exp.Into)
    ):
        raise _field_error(field, gettext("候选数据源仅支持只读查询"))
    return sql


def platform_dependencies(schema: Iterable[dict]) -> set[UUID]:
    return {parameter["source"]["uid"] for parameter in schema if parameter["source"]["kind"] == "platform"}


class ToolDataSources(ToolInputPermissionMixin):
    """按当前范围验证共享来源，并为候选查询和执行重验复用同一套参数绑定。

    管理草稿按来源声明查询，已保存工具按字段绑定查询。执行时再次按父字段优先的顺序验证选值。
    缓存仅在一次请求内有效。后续请求会重新读取配置、授权和候选，以感知管理端变更。
    """

    def __init__(self, namespace: str, scene_ids: Iterable[int]) -> None:
        self.namespace = namespace
        self._scene_ids = set(scene_ids)
        self._sources = {}
        self._schemas = {}
        self._candidates = {}
        self._source_scopes = {}
        self._loaded_directory = False

    @classmethod
    def for_management(cls, namespace: str, scope: ScopeContext | None) -> Self:
        """管理入口完成鉴权后，按实际启用的范围与来源绑定求交。"""
        return cls(namespace, active_tool_scope_scenes(scope).values_list("scene_id", flat=True))

    @classmethod
    def for_consumer(cls, namespace: str, scope: ScopeContext, permission: ScopePermission) -> Self:
        """正式查询和执行只在当前用户可查看的场景内使用候选。"""
        return cls(namespace, permission.get_scene_ids(scope, ActionEnum.VIEW_SCENE))

    def _get_source(self, uid: UUID) -> ToolDataSource:
        """同一次请求内复用已启用的来源，避免多级依赖重复读取配置。"""
        if uid not in self._sources and not self._loaded_directory:
            self._sources[uid] = ToolDataSource.objects.filter(
                namespace=self.namespace, uid=uid, is_enabled=True
            ).first()
        if (source := self._sources.get(uid)) is None:
            raise ToolDataSourceDoesNotExist()
        return source

    def _schema(self, source: ToolDataSource) -> dict[str, dict]:
        if source.uid not in self._schemas:
            schema = ToolDataSourceParameterSerializer(data=source.parameter_schema, many=True)
            if not schema.is_valid():
                raise ValidationError(gettext("数据源参数声明无效，请联系管理员"))
            self._schemas[source.uid] = {parameter["name"]: parameter for parameter in schema.validated_data}
        return self._schemas[source.uid]

    def _authorize_sources(
        self, source_uids: Iterable[UUID], tool_uid: str | None = None, *, tool_binding: ResourceBinding | None = None
    ) -> set[int]:
        """逐层缩小场景交集，工具和每个依赖各自可见仍须落在同一启用场景。"""
        scene_ids = self._scene_ids
        if tool_binding is not None:
            scene_ids = get_binding_visible_scenes(tool_binding, scene_ids)
        elif tool_uid is not None:
            scene_ids = get_resource_visible_scenes(BindingResourceType.TOOL, tool_uid, scene_ids)

        pending = set(source_uids)
        checked = set()
        while pending:
            source_uid = pending.pop()
            if source_uid in checked:
                continue
            source = self._get_source(source_uid)
            if source_uid not in self._source_scopes and not self._loaded_directory:
                self._source_scopes[source_uid] = get_resource_visible_scenes(
                    BindingResourceType.TOOL_DATA_SOURCE, source_uid, self._scene_ids
                )
            scene_ids = scene_ids & self._source_scopes.get(source_uid, set())
            if not scene_ids:
                raise ToolDataSourceDoesNotExist()
            checked.add(source.uid)
            pending.update(platform_dependencies(self._schema(source).values()))
        return scene_ids

    def list_sources(self) -> list[ToolDataSource]:
        """目录批量预取授权。即使子来源本身可见，也要排除无法访问上级来源的项。"""
        sources = list(ToolDataSource.objects.filter(namespace=self.namespace, is_enabled=True).order_by("name", "uid"))
        self._sources.update({source.uid: source for source in sources})
        bindings = BindingMetadataHelper.get_binding_map(
            BindingResourceType.TOOL_DATA_SOURCE, self._sources, prefetch_related=("binding_scenes",)
        )
        self._source_scopes = {
            source.uid: get_binding_visible_scenes(bindings[str(source.uid)], self._scene_ids)
            for source in sources
            if str(source.uid) in bindings
        }
        self._loaded_directory = True
        available = []
        for source in sources:
            try:
                self._authorize_sources([source.uid])
            except (ToolDataSourceDoesNotExist, ValidationError):
                continue
            available.append(source)
        return available

    def query_draft(self, source_uid: UUID, values: dict) -> list[dict]:
        """管理草稿没有已保存的字段绑定，仅按数据源声明解析参数。"""
        self._authorize_sources([source_uid])
        source = self._get_source(source_uid)
        return self._query(source, self._params(source, values, source.name), source.name)

    def query_field(
        self, tool: Tool, raw_name: str, values: dict, username: str, *, parent_values: dict | None = None
    ) -> list[dict]:
        """正式候选和执行都先验证上级选值，避免在下级查询中跳过上级的范围限制。"""
        fields = self._fields(tool.config)
        field = fields.get(raw_name)
        # 隐藏字段可参与下级选值和执行校验，但使用者不能直接枚举它的候选。
        if not isinstance(field, ApiDynamicSelectInputVariable) or not field.is_show:
            raise ToolDataSourceDoesNotExist()
        scene_ids = self._authorize_sources([field.data_source.uid], tool_uid=tool.uid)
        parents = {}
        self._check_field(field, fields, set(), parents)
        parents.pop(raw_name)
        bindings = field.data_source.param_bindings
        if values.keys() - bindings.keys():
            raise _field_error(raw_name, gettext("含有工具未绑定的数据源参数"))
        source = self._get_source(field.data_source.uid)
        params = self._params(source, values, raw_name)

        # 同一表单字段可绑定多个 SQL 参数，校验和查询必须使用同一个值。
        inputs = {}
        for param, name in bindings.items():
            value = values.get(param)
            if name in inputs and (type(inputs[name]) is not type(value) or inputs[name] != value):
                raise _field_error(name, gettext("同一字段的依赖值不一致"))
            inputs[name] = value
        self._complete_parent_inputs(tool, scene_ids, parents, fields, inputs, parent_values or {})
        hidden = [{"raw_name": name, "value": value} for name, value in inputs.items() if not fields[name].is_show]
        self._validate_input_defaults(tool, hidden, username)
        for parent in parents.values():
            if not parent.is_empty(inputs.get(parent.raw_name)):
                self._validate_selection(parent, inputs)
        return self._query(source, params, raw_name)

    @staticmethod
    def _complete_parent_inputs(
        tool: Tool, scene_ids: set[int], parents: dict, fields: dict, inputs: dict, parent_values: dict
    ) -> None:
        """从选中的父字段逐层补足间接依赖，未选的可选分支不触发查询。"""
        overrides = (tool.config.get("default_value_overrides") or {}).get("scenes", {})
        remaining = dict(parent_values)
        for parent in reversed(parents.values()):
            if parent.is_empty(inputs.get(parent.raw_name)):
                continue
            for name in parent.data_source.param_bindings.values():
                if name in inputs:
                    continue
                dependency = fields[name]
                if dependency.is_show:
                    inputs[name] = remaining.pop(name, None)
                else:
                    # 只在依赖链共同可见的场景取值。跨场景不一致时不任选某个覆盖值，
                    # 沿用原始默认值，由执行侧的默认值权限校验判断是否可用。
                    default = dependency.default_value
                    values = [overrides.get(str(sid), {}).get(name, default) for sid in scene_ids]
                    first = values[0]
                    consistent = all(type(value) is type(first) and value == first for value in values)
                    inputs[name] = first if consistent else default
        if remaining:
            raise _field_error(next(iter(remaining)), gettext("只能补充上级候选所需的可见字段"))

    def validate_config(
        self,
        config: dict | ApiToolRequestConfig,
        tool_uid: str | None = None,
        *,
        tool_binding: ResourceBinding | None = None,
    ) -> list[ApiDynamicSelectInputVariable]:
        """检查数据源交集与字段绑定，返回可按父字段优先重验的顺序。"""
        fields = self._fields(config)
        dynamic_fields = [field for field in fields.values() if isinstance(field, ApiDynamicSelectInputVariable)]
        if dynamic_fields:
            if (
                tool_binding is not None
                and tool_binding.binding_type == BindingType.PLATFORM_BINDING
                and tool_binding.visibility_type not in {VisibilityScope.ALL_SCENES, VisibilityScope.SPECIFIC_SCENES}
            ):
                raise ValidationError(gettext("含动态数据源字段的工具仅支持配置场景可见范围"))
            self._authorize_sources(
                (field.data_source.uid for field in dynamic_fields), tool_uid=tool_uid, tool_binding=tool_binding
            )
        ordered = {}
        for field in dynamic_fields:
            self._check_field(field, fields, set(), ordered)
        return list(ordered.values())

    def validate_execution(
        self, config: dict | ApiToolRequestConfig, variables: Iterable[ToolVariable], tool_uid: str | None = None
    ) -> None:
        """用本次请求入参先核验上游选值，再查询依赖它的候选。"""
        dynamic_fields = self.validate_config(config, tool_uid)
        if not dynamic_fields:
            return
        values = {}
        declared_names = dynamic_input_names(dynamic_fields)
        for variable in variables:
            name = variable.raw_name
            if name in declared_names and name in values:
                raise _field_error(name, gettext("输入重复"))
            values[name] = variable.value

        for field in dynamic_fields:
            selected = values.get(field.raw_name)
            if field.is_empty(selected):
                if field.required:
                    raise _field_error(field.raw_name, gettext("缺少必填选项"))
                continue
            self._validate_selection(field, values)

    def _validate_selection(self, field: ApiDynamicSelectInputVariable, values: dict) -> None:
        """提交时重新查询当前依赖下的候选，防止沿用切换业务前的旧账号。"""
        selected = values[field.raw_name]
        dependencies = {param: values.get(name) for param, name in field.data_source.param_bindings.items()}
        source = self._get_source(field.data_source.uid)
        params = self._params(source, dependencies, field.raw_name)
        candidates = self._query(source, params, field.raw_name)
        # JSON 数字可直接比较，布尔值与数字分开，避免 Python 将 true 当作 1。
        if not any(
            item["value"] == selected and isinstance(item["value"], bool) == isinstance(selected, bool)
            for item in candidates
        ):
            raise _field_error(field.raw_name, gettext("所选值已失效，请重新选择"))

    @staticmethod
    def _fields(config: dict | ApiToolRequestConfig) -> dict:
        if not isinstance(config, ApiToolRequestConfig):
            try:
                config = ApiToolRequestConfig.model_validate(config)
            except PydanticValidationError:
                raise ValidationError(gettext("API 工具配置无效，请联系管理员检查请求参数映射")) from None
        return {field.raw_name: field for field in config.input_variable}

    def _check_field(
        self, field: ApiDynamicSelectInputVariable, fields: dict, visiting: set[str], checked: dict
    ) -> None:
        """沿依赖关系向上校验。visiting 是当前路径，用来识别环；checked 按父字段优先保存已验证的字段。"""
        name = field.raw_name
        if name in visiting:
            raise _field_error(name, gettext("数据源依赖不能成环"))
        if name in checked:
            return
        visiting.add(name)
        schema = self._schema(self._get_source(field.data_source.uid))
        bindings = field.data_source.param_bindings
        invalid_names = set(bindings) - set(schema)
        missing_names = {name for name, param in schema.items() if param["required"] and name not in bindings}
        if invalid_names or missing_names:
            raise _field_error(name, gettext("数据源参数绑定不完整或已变更"))
        for parameter_name, raw_name in bindings.items():
            origin = schema[parameter_name]["source"]
            dependency = fields.get(raw_name)
            if origin["kind"] == "platform":
                if (
                    not isinstance(dependency, ApiDynamicSelectInputVariable)
                    or dependency.data_source.uid != origin["uid"]
                ):
                    raise _field_error(name, gettext("参数 %(parameter)s 的平台来源不匹配") % {"parameter": parameter_name})
                self._check_field(dependency, fields, visiting, checked)
            elif dependency is None or dependency.field_category != origin["field_category"]:
                raise _field_error(name, gettext("参数 %(parameter)s 的字段类型不匹配") % {"parameter": parameter_name})
        visiting.remove(name)
        # 完成父字段遍历后再加入，执行时先拒绝失效的父选项，再查依赖它的候选。
        checked[name] = field

    @staticmethod
    def _bound_value(parameter: dict, value: Any) -> Any:
        """按来源组件转换 SQL 绑定值。人员多选保留列表，发往三方 API 时才由请求解析器拼接。"""
        category = _category(parameter)
        if category == ApiFieldCategory.DYNAMIC_SELECT:
            # 平台依赖的类型由父候选决定，交给 SQL 模板按原类型绑定。
            if not _is_candidate_value(value):
                raise ValueError
            return value
        if category == FieldCategory.NUMBER_INPUT:
            if type(value) not in (int, float) or not _is_candidate_value(value):
                raise ValueError
            return value
        if category == FieldCategory.TIME_SELECT:
            if type(value) is not int:
                raise ValueError
            return value
        if category == FieldCategory.TIME_RANGE_SELECT:
            if not isinstance(value, list) or len(value) != 2 or any(type(item) is not int for item in value):
                raise ValueError
            if value[0] > value[1]:
                raise ValueError
            return value
        if category == FieldCategory.SINGLE_PERSON_SELECT:
            return normalize_single_person(value)
        if category == FieldCategory.PERSON_SELECT:
            if _is_multiple(parameter):
                if not isinstance(value, (str, list)):
                    raise ValueError
                people = normalize_person_list(value)
                if any(not isinstance(item, str) or not item or "," in item for item in people):
                    raise ValueError
                return people
            # 存量单人依赖允许人员选择器传入单元素列表。
            if isinstance(value, list) and len(value) == 1:
                value = value[0]
            return normalize_single_person(value)
        if _is_multiple(parameter):
            if not isinstance(value, list) or not all(isinstance(item, str) and item.strip() for item in value):
                raise ValueError
            return value
        if not isinstance(value, str) or not value.strip():
            raise ValueError
        return value

    def _params(self, source: ToolDataSource, values: dict, field: str) -> dict:
        """按数据源参数名绑定 SQL。时间拆分使用来源定义的列名，与工具提交字段名独立。"""
        schema = self._schema(source)
        if set(values) - set(schema):
            raise _field_error(field, gettext("含有未声明的数据源参数"))
        bound = {}
        for name, parameter in schema.items():
            value = values.get(name)
            if api_input_is_empty(_category(parameter), value):
                if parameter["required"]:
                    raise _field_error(field, gettext("缺少参数 %(parameter)s") % {"parameter": name})
                continue
            try:
                value = self._bound_value(parameter, value)
            except ValueError:
                raise _field_error(field, gettext("参数 %(parameter)s 格式错误") % {"parameter": name}) from None
            if _category(parameter) == FieldCategory.TIME_RANGE_SELECT:
                split = parameter["split_config"]
                bound[split["start_field"]], bound[split["end_field"]] = value
            else:
                bound[name] = value
        return bound

    def validate_template(self, source: ToolDataSource) -> set[UUID]:
        """试渲染必填字段及传入可选字段两种常见形态。"""
        schema = self._schema(source)
        if not source.sql_template:
            return platform_dependencies(schema.values())
        values = {name: _sample_value(parameter) for name, parameter in schema.items()}
        required_values = {name: values[name] for name, parameter in schema.items() if parameter["required"]}
        for example in (values, required_values) if required_values != values else (values,):
            render_candidate_sql(source.sql_template, self._params(source, example, source.name), source.name)
        return platform_dependencies(schema.values())

    def _query(self, source: ToolDataSource, params: dict, field: str) -> list[dict]:
        """使用已校验的 SQL 参数查询已授权来源，候选仅投影原值与展示文本。"""
        cache_key = (source.uid, json.dumps(params, sort_keys=True, ensure_ascii=False))
        if cache_key in self._candidates:
            return self._candidates[cache_key]
        sql = render_candidate_sql(source.sql_template, params, field)
        try:
            # 沿用用户画像的 Debug Query 地址，候选 SQL 继续跳过请求采集。
            result = bkbase_query.query_sync(
                sql,
                debug=True,
                collect_data=False,
                scene="api_tool_candidate",
                request_timeout=settings.API_TOOL_CANDIDATE_QUERY_TIMEOUT,
            )
        except APIRequestError:
            raise _field_error(field, gettext("候选查询失败，请稍后重试")) from None

        rows = result.get("list", [])
        if not isinstance(rows, list):
            raise _field_error(field, gettext("候选查询必须返回列表"))
        items = []
        for row in rows:
            if not isinstance(row, dict) or not _is_candidate_value(row.get("value")) or "label" not in row:
                raise _field_error(field, gettext("候选查询必须返回标量 value 和 label"))
            # 仅补齐展示文本，避免将 0 和 False 当成空标签或改变后续依赖绑定的值类型。
            label = "" if row["label"] is None else str(row["label"]).strip()
            items.append({"value": row["value"], "label": label or str(row["value"])})
        self._candidates[cache_key] = items
        return items
