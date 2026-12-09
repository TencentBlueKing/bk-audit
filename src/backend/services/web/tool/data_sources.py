"""API 工具共享数据源的候选查询与选中值校验。"""
import json
import math

import sqlglot
from bk_resource.exceptions import APIRequestError
from django.utils.translation import gettext
from sqlglot import exp

from apps.permission.handlers.actions import ActionEnum
from core.exceptions import ValidationError
from services.web.bkbase import query as bkbase_query
from services.web.common.constants import BindingResourceType
from services.web.common.scope_permission import ScopeContext, ScopePermission
from services.web.scene.constants import BindingType, VisibilityScope
from services.web.tool.constants import (
    ApiDynamicSelectInputVariable,
    ApiToolRequestConfig,
    FieldCategory,
)
from services.web.tool.exceptions import (
    SmartPageBindParamMissingError,
    SmartPageSqlTemplateRenderError,
    ToolDataSourceDoesNotExist,
)
from services.web.tool.executor.smart_page import render_sql_template
from services.web.tool.models import ToolDataSource
from services.web.tool.permissions import (
    active_tool_scope_scenes,
    get_binding_visible_scenes,
    get_resource_visible_scenes,
)
from services.web.tool.serializer_data_sources import ToolDataSourceParameterSerializer


def tool_request_scope(request_data):
    """从接口已校验的入参取得范围，执行和候选查询沿用同一范围语义。"""
    scope_type = request_data.get("scope_type")
    return ScopeContext(scope_type, request_data.get("scope_id")) if scope_type else None


def _field_error(field, message):
    return ValidationError(gettext("字段 %(field)s：%(message)s") % {"field": field, "message": message})


def _is_candidate_value(value):
    return type(value) in (str, int, bool) or (isinstance(value, float) and math.isfinite(value))


class ToolDataSources:
    """按当前范围验证共享来源，并为候选查询和执行重验复用同一套参数绑定。

    缓存仅在一次请求内有效。后续请求会重新读取配置、授权和候选，以感知管理端变更。
    """

    def __init__(self, namespace, scene_ids):
        self.namespace = namespace
        self._scene_ids = set(scene_ids)
        self._sources = {}
        self._schemas = {}
        self._candidates = {}

    @classmethod
    def for_management(cls, namespace, scope):
        """管理入口完成鉴权后，按实际启用的范围与来源绑定求交。"""
        return cls(namespace, active_tool_scope_scenes(scope).values_list("scene_id", flat=True))

    @classmethod
    def for_consumer(cls, namespace, scope, permission: ScopePermission):
        """正式查询和执行只在当前用户可查看的场景内使用候选。"""
        return cls(namespace, permission.get_scene_ids(scope, ActionEnum.VIEW_SCENE))

    def _get_source(self, uid):
        if uid not in self._sources:
            source = ToolDataSource.objects.filter(namespace=self.namespace, uid=uid, is_enabled=True).first()
            if source is None:
                raise ToolDataSourceDoesNotExist()
            self._sources[uid] = source
        return self._sources[uid]

    def _schema(self, source):
        if source.uid not in self._schemas:
            schema = ToolDataSourceParameterSerializer(data=source.parameter_schema, many=True)
            if not schema.is_valid():
                raise ValidationError(gettext("数据源参数声明无效，请联系管理员"))
            self._schemas[source.uid] = {parameter["name"]: parameter for parameter in schema.validated_data}
        return self._schemas[source.uid]

    def _authorize_sources(self, source_uids, tool_uid=None, *, tool_binding=None):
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
            scene_ids = get_resource_visible_scenes(BindingResourceType.TOOL_DATA_SOURCE, source.uid, scene_ids)
            if not scene_ids:
                raise ToolDataSourceDoesNotExist()
            checked.add(source.uid)
            pending.update(
                parameter["source"]["uid"]
                for parameter in self._schema(source).values()
                if parameter["source"]["kind"] == "platform"
            )

    def list_sources(self):
        sources = list(ToolDataSource.objects.filter(namespace=self.namespace, is_enabled=True).order_by("name", "uid"))
        self._sources.update({source.uid: source for source in sources})
        available = []
        for source in sources:
            try:
                self._authorize_sources([source.uid])
            except (ToolDataSourceDoesNotExist, ValidationError):
                continue
            available.append(source)
        return available

    def query_draft(self, source_uid, values):
        self._authorize_sources([source_uid])
        source = self._get_source(source_uid)
        return self._query(source, values, source.name)

    def query_field(self, tool, raw_name, values):
        """用已保存工具的字段定位数据源，调用方只提供当前依赖值。"""
        fields = self._fields(tool.config)
        field = fields.get(raw_name)
        if not isinstance(field, ApiDynamicSelectInputVariable):
            raise ToolDataSourceDoesNotExist()
        self._authorize_sources([field.data_source.uid], tool_uid=tool.uid)
        self._check_field(field, fields, set(), {})
        return self._query(self._get_source(field.data_source.uid), values, field.raw_name)

    def validate_config(self, config, tool_uid=None, *, tool_binding=None):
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

    def validate_execution(self, config, variables, tool_uid=None):
        """用本次请求入参先核验上游选值，再查询依赖它的候选。"""
        dynamic_fields = self.validate_config(config, tool_uid)
        if not dynamic_fields:
            return
        values = {}
        declared_names = {
            name for field in dynamic_fields for name in (field.raw_name, *field.data_source.param_bindings.values())
        }
        for variable in variables:
            name = variable["raw_name"]
            if name in declared_names and name in values:
                raise _field_error(name, gettext("输入重复"))
            values[name] = variable.get("value")

        for field in dynamic_fields:
            selected = values.get(field.raw_name)
            if selected is None:
                if field.required:
                    raise _field_error(field.raw_name, gettext("请选择有效选项"))
                continue
            dependencies = {
                parameter: values.get(raw_name) for parameter, raw_name in field.data_source.param_bindings.items()
            }
            candidates = self._query(self._get_source(field.data_source.uid), dependencies, field.raw_name)
            # JSON 数字可直接比较，布尔值与数字分开，避免 Python 将 true 当作 1。
            if not any(
                item["value"] == selected and isinstance(item["value"], bool) == isinstance(selected, bool)
                for item in candidates
            ):
                raise _field_error(field.raw_name, gettext("所选值已失效，请重新选择"))

    @staticmethod
    def _fields(config):
        return {field.raw_name: field for field in ApiToolRequestConfig.model_validate(config).input_variable}

    def _check_field(self, field, fields, visiting, checked):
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
    def _bound_value(parameter, value):
        origin = parameter["source"]
        value_type = parameter["value_type"]
        if origin["kind"] == "platform":
            # 平台依赖的类型由父候选决定，交给 SQL 模板按原类型绑定。
            if not _is_candidate_value(value):
                raise ValueError
            return value
        if value_type == "time_range":
            if not isinstance(value, list) or len(value) != 2 or any(type(item) is not int for item in value):
                raise ValueError
            if value[0] > value[1]:
                raise ValueError
            return value
        is_person = origin["field_category"] == FieldCategory.PERSON_SELECT
        if value_type == "string_list":
            if is_person and isinstance(value, str):
                # 存量 API 工具执行会把人员列表提交为逗号分隔字符串。
                value = value.split(",")
            if not isinstance(value, list) or not all(isinstance(item, str) and item.strip() for item in value):
                raise ValueError
            if is_person:
                if any("," in item for item in value):
                    raise ValueError
                return [item.strip() for item in value]
            return value
        if is_person:
            if isinstance(value, list) and len(value) == 1:
                value = value[0]
            if not isinstance(value, str) or "," in value:
                raise ValueError
            value = value.strip()
        if not isinstance(value, str) or not value.strip():
            raise ValueError
        return value

    def _params(self, source, values, field):
        schema = self._schema(source)
        if set(values) - set(schema):
            raise _field_error(field, gettext("含有未声明的数据源参数"))
        bound = {}
        for name, parameter in schema.items():
            value = values.get(name)
            if value is None or (parameter["source"]["kind"] == "builtin" and value in ("", [])):
                if parameter["required"]:
                    raise _field_error(field, gettext("缺少参数 %(parameter)s") % {"parameter": name})
                continue
            try:
                value = self._bound_value(parameter, value)
            except ValueError:
                raise _field_error(field, gettext("参数 %(parameter)s 格式错误") % {"parameter": name}) from None
            if parameter["value_type"] == "time_range":
                split = parameter["split_config"]
                bound[split["start_field"]], bound[split["end_field"]] = value
            else:
                bound[name] = value
        return bound

    def _query(self, source, values, field):
        """只读查询已授权来源，候选仅投影原值与展示文本。"""
        params = self._params(source, values, field)
        cache_key = (source.uid, json.dumps(params, sort_keys=True, ensure_ascii=False))
        if cache_key in self._candidates:
            return self._candidates[cache_key]
        try:
            sql = render_sql_template(source.sql_template, params, quote_scalar_strings=True)
            statements = [statement for statement in sqlglot.parse(sql, read="hive") if statement is not None]
        except (SmartPageBindParamMissingError, SmartPageSqlTemplateRenderError, sqlglot.errors.SqlglotError):
            raise _field_error(field, gettext("候选查询配置无效，请联系管理员")) from None
        if len(statements) != 1 or not isinstance(statements[0], (exp.Select, exp.SetOperation)):
            raise _field_error(field, gettext("候选数据源仅支持只读查询"))
        if statements[0].find(exp.DML, exp.DDL, exp.Command, exp.Into):
            raise _field_error(field, gettext("候选数据源仅支持只读查询"))
        try:
            # 沿用用户画像的 Debug Query 地址，候选 SQL 继续跳过请求采集。
            result = bkbase_query.query_sync(sql, debug=True, collect_data=False)
        except APIRequestError:
            raise _field_error(field, gettext("候选查询失败，请稍后重试")) from None

        rows = result.get("list", [])
        if not isinstance(rows, list) or any(
            not isinstance(row, dict) or not _is_candidate_value(row.get("value")) or row.get("label") is None
            for row in rows
        ):
            raise _field_error(field, gettext("候选查询必须返回标量 value 和 label"))
        items = [{"value": row["value"], "label": str(row["label"])} for row in rows]
        self._candidates[cache_key] = items
        return items
