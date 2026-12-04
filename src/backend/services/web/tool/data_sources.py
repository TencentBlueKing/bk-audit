"""Shared API-tool candidate binding and validation."""
import json

import sqlglot
from bk_resource.exceptions import APIRequestError
from django.utils.translation import gettext
from sqlglot import exp

from apps.permission.handlers.actions import ActionEnum
from core.exceptions import ValidationError
from services.web.bkbase import query as bkbase_query
from services.web.common.constants import BindingResourceType
from services.web.common.scope_permission import ScopeContext, ScopePermission
from services.web.scene.constants import SceneStatus
from services.web.scene.models import Scene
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
from services.web.tool.permissions import get_resource_visible_scenes
from services.web.tool.serializers import ToolDataSourceParameterSerializer


def tool_request_scope(request_data):
    """Use the validated scope from the route's designated request input."""
    scope_type = request_data.get("scope_type")
    return ScopeContext(scope_type, request_data.get("scope_id")) if scope_type else None


def _field_error(field, message):
    return ValidationError(gettext("字段 %(field)s：%(message)s") % {"field": field, "message": message})


class ToolDataSources:
    """Resolve live source definitions and scope permissions for one request."""

    def __init__(self, namespace, username, scope):
        self.namespace = namespace
        self.permission = ScopePermission(username)
        self.scope = scope
        self._sources = {}
        self._schemas = {}
        self._candidates = {}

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

    def _visible_scenes(self):
        if self.scope is not None:
            return set(self.permission.get_scene_ids(self.scope, ActionEnum.VIEW_SCENE))
        return set(Scene.objects.filter(status=SceneStatus.ENABLED).values_list("scene_id", flat=True))

    def _authorize_sources(self, source_uids, tool_uid=None):
        """All participating sources and the tool must share one accessible scene."""
        scene_ids = self._visible_scenes()
        if tool_uid is not None:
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
        fields = self._fields(tool.config)
        field = fields.get(raw_name)
        if not isinstance(field, ApiDynamicSelectInputVariable):
            raise ToolDataSourceDoesNotExist()
        self._authorize_sources([field.data_source.uid], tool_uid=tool.uid)
        self._check_field(field, fields, set(), {})
        return self._query(self._get_source(field.data_source.uid), values, field.raw_name)

    def validate_config(self, config, tool_uid=None):
        """Check source visibility, declared bindings and dependency cycles."""
        fields = self._fields(config)
        dynamic_fields = [field for field in fields.values() if isinstance(field, ApiDynamicSelectInputVariable)]
        if dynamic_fields:
            self._authorize_sources((field.data_source.uid for field in dynamic_fields), tool_uid=tool_uid)
        ordered = {}
        for field in dynamic_fields:
            self._check_field(field, fields, set(), ordered)
        return list(ordered.values())

    def validate_execution(self, config, variables, tool_uid=None):
        """Check selected values using the inputs that will be sent to the API."""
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
            if selected is None and not field.required:
                continue
            if not isinstance(selected, str) or not selected:
                raise _field_error(field.raw_name, gettext("请选择有效选项"))
            dependencies = {
                parameter: values.get(raw_name) for parameter, raw_name in field.data_source.param_bindings.items()
            }
            candidates = self._query(self._get_source(field.data_source.uid), dependencies, field.raw_name)
            if not any(item["value"] == selected for item in candidates):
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
        checked[name] = field

    @staticmethod
    def _bound_value(parameter, value):
        origin = parameter["source"]
        value_type = parameter["value_type"]
        if value_type == "time_range":
            if not isinstance(value, list) or len(value) != 2 or any(type(item) is not int for item in value):
                raise ValueError
            if value[0] > value[1]:
                raise ValueError
            return value
        if value_type == "string_list":
            if not isinstance(value, list) or not all(isinstance(item, str) and item.strip() for item in value):
                raise ValueError
            return value
        if origin.get("field_category") == FieldCategory.PERSON_SELECT:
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
            if value is None or value == "" or value == []:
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
            result = bkbase_query.query_sync(sql, collect_data=False)
        except APIRequestError:
            raise _field_error(field, gettext("候选查询失败，请稍后重试")) from None

        rows = result.get("list", [])
        if not isinstance(rows, list) or any(
            not isinstance(row, dict) or row.get("value") is None or row.get("label") is None for row in rows
        ):
            raise _field_error(field, gettext("候选查询必须返回 value 和 label"))
        items = [{"value": str(row["value"]), "label": str(row["label"])} for row in rows]
        self._candidates[cache_key] = items
        return items
