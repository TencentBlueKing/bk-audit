import inspect
import re
from typing import Any, Dict

from drf_spectacular.openapi import AutoSchema
from drf_spectacular.plumbing import is_list_serializer
from drf_spectacular.settings import spectacular_settings
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter
from rest_framework import serializers as drf_serializers


def error_envelope_schema(*, code_description: str = "平台错误码", errors_description: str = "可选的错误诊断信息。") -> Dict[str, Any]:
    """声明 Web 和 MCP 共用的 APIRenderer 错误信封，领域说明由各入口提供。"""

    return {
        "type": "object",
        "required": ["result", "code", "message", "request_id", "trace_id", "data"],
        "properties": {
            "result": {"type": "boolean"},
            "code": {
                "oneOf": [{"type": "integer"}, {"type": "string"}],
                "description": code_description,
            },
            "message": {"type": "string", "nullable": True},
            "request_id": {"type": "string", "nullable": True},
            "trace_id": {"type": "string", "nullable": True},
            "data": {
                "nullable": True,
                "description": "普通错误为 null；IAM 权限错误沿用平台权限申请数据。",
            },
            "errors": {"nullable": True, "description": errors_description},
        },
    }


class BKResourceAutoSchema(AutoSchema):
    """
    自定义 AutoSchema 以适配 bk_resource.viewsets.ResourceViewSet
    """

    def _get_action_for_route(self, route):
        """
        根据 ResourceRoute 推断 DRF action 名称
        """
        if route.endpoint:
            return route.endpoint

        # 映射表
        mapping = {
            "GET": "retrieve" if route.pk_field else "list",
            "POST": "create",
            "PUT": "update",
            "PATCH": "partial_update",
            "DELETE": "destroy",
        }
        return mapping.get(route.method.upper())

    def _get_matched_route(self):
        """获取当前 action 匹配的 ResourceRoute"""
        view = self.view
        if hasattr(view, 'resource_routes'):
            for route in view.resource_routes:
                if view.action == self._get_action_for_route(route):
                    return route
        return None

    def _get_path_parameter_names(self):
        """提取当前路由模板中的路径参数，避免它们重复出现在 body 或 query schema。"""
        return set(re.findall(r"\{([\w-]+)\}", self.path))

    def get_request_serializer(self):
        route = self._get_matched_route()
        if route:
            req_serializer = route.resource_class.RequestSerializer
            if req_serializer:
                serializer = req_serializer()
                for field_name in self._get_path_parameter_names():
                    serializer.fields.pop(field_name, None)
                return serializer
        return super().get_request_serializer()

    def _is_list_view(self, serializer=None):
        """按真实响应声明判断是否生成数组 schema。"""

        route = self._get_matched_route()
        if route:
            return route.enable_paginate or is_list_serializer(serializer)
        return super()._is_list_view(serializer)

    def get_operation_id(self):
        """按 ResourceRoute 的集合/详情语义生成稳定的 operationId。"""

        operation_id = super().get_operation_id()
        route = self._get_matched_route()
        if not route or self.method != "GET":
            return operation_id

        # 上游已负责路径分词、格式后缀与配置校验，平台只修正
        # bk_resource 集合路由可能返回对象包装时的 list/retrieve 动作语。
        action = "list" if route.enable_paginate or not route.pk_field else "retrieve"
        tokens = operation_id.split("_")
        action_index = 0 if spectacular_settings.OPERATION_ID_METHOD_POSITION == "PRE" else -1
        tokens[action_index] = action
        return "_".join(tokens)

    def _get_paginator(self):
        """仅为当前 ResourceRoute 显式启用的接口生成分页响应包装。"""

        route = self._get_matched_route()
        if route and not route.enable_paginate:
            return None
        return super()._get_paginator()

    def get_operation(self, *args, **kwargs):
        """Resource 按需声明错误码与下载格式，未声明的接口保持默认契约。"""
        operation = super().get_operation(*args, **kwargs)
        route = self._get_matched_route()
        if not operation or not route:
            return operation
        resource = route.resource_class
        for code, description in getattr(resource, "openapi_errors", {}).items():
            operation["responses"][str(code)] = {
                "description": description,
                "content": {"application/json": {"schema": error_envelope_schema()}},
            }
        if getattr(resource, "openapi_binary_media_types", ()):
            response = operation["responses"]["200"]
            response["description"] = "鉴权后的文件字节流，Content-Type 根据实际文件设置"
            response["headers"] = {
                "Content-Disposition": {
                    "description": "inline 或 attachment，含安全编码的文件名",
                    "schema": {"type": "string"},
                },
                "Content-Type": {"description": "实际文件媒体类型", "schema": {"type": "string"}},
            }
        return operation

    def get_response_serializers(self):
        route = self._get_matched_route()
        if route:
            media_types = getattr(route.resource_class, "openapi_binary_media_types", ())
            if media_types:
                return {(200, media_type): OpenApiTypes.BINARY for media_type in media_types}
            serializer = route.resource_class.ResponseSerializer or route.resource_class.serializer_class
            if serializer:
                if route.resource_class.many_response_data and not route.enable_paginate:
                    # 自定义 action 名称无法稳定触发 drf-spectacular 的 list 推断，
                    # 直接按 bk_resource 运行时声明构造数组响应。
                    serializer = serializer(many=True)
                # bk_resource 的 ResourceRoute 无论动作名称为何，运行时成功响应均为 200。
                # drf-spectacular 会把默认 POST/create 推断为 201，这里显式对齐真实协议。
                if route.method == "POST":
                    return {200: serializer}
                return serializer
            # 没有 ResponseSerializer（如文件下载接口），返回二进制响应类型
            return OpenApiTypes.BINARY
        return super().get_response_serializers()

    def _get_response_for_code(self, serializer, status_code, media_types=None, direction="response"):
        """把 ResourceViewSet 的成功 JSON schema 放入 APIRenderer 标准信封。"""

        response = super()._get_response_for_code(serializer, status_code, media_types, direction)
        if not self._get_matched_route() or not str(status_code).startswith("2") or serializer is OpenApiTypes.BINARY:
            return response

        for media_type, media in response.get("content", {}).items():
            if media_type == "application/json" or media_type.endswith("+json"):
                media["schema"] = self._success_envelope_schema(media["schema"])
        return response

    @staticmethod
    def _success_envelope_schema(data_schema):
        """声明 APIRenderer 的标准成功响应，data 保留原始列表和分页结构。"""

        return {
            "type": "object",
            "required": ["result", "code", "data", "message", "request_id", "trace_id"],
            "properties": {
                "result": {"type": "boolean"},
                "code": {"type": "integer"},
                "data": data_schema,
                "message": {"type": "string", "nullable": True},
                "request_id": {"type": "string"},
                "trace_id": {"type": "string", "nullable": True},
            },
        }

    def get_override_parameters(self):
        params = super().get_override_parameters()
        route = self._get_matched_route()
        if route:
            serializer_class = route.resource_class.RequestSerializer
            if serializer_class:
                try:
                    serializer = serializer_class()
                    path_parameter_names = self._get_path_parameter_names()
                    for field_name, field in serializer.fields.items():
                        if field_name in path_parameter_names:
                            location = OpenApiParameter.PATH
                        elif route.method.upper() == "GET":
                            location = OpenApiParameter.QUERY
                        else:
                            continue

                        parameter_options = self._get_parameter_options(field)
                        if getattr(route.resource_class, "openapi_binary_media_types", ()) and isinstance(
                            field.default, str
                        ):
                            parameter_options["default"] = field.default
                        params.append(
                            OpenApiParameter(
                                name=field_name,
                                location=location,
                                description=str(field.help_text or field.label or field_name),
                                required=True if location == OpenApiParameter.PATH else field.required,
                                **parameter_options,
                            )
                        )
                except Exception:
                    pass
            # 如果开启了分页，添加分页参数
            if route.enable_paginate:
                params.extend(
                    [
                        OpenApiParameter("page", type=int, location=OpenApiParameter.QUERY, description="Page number"),
                        OpenApiParameter(
                            "page_size", type=int, location=OpenApiParameter.QUERY, description="Page size"
                        ),
                    ]
                )
        return params

    @staticmethod
    def _get_parameter_options(field):
        """将 DRF 字段转换为 OpenAPI 参数配置，并保留 ListField 子类语义。"""

        is_list = isinstance(field, drf_serializers.ListField)
        value_field = field.child if is_list else field

        # 使用 isinstance 支持 FlexibleListField 等自定义子类，而非只匹配字段的精确类型。
        field_type_map = (
            (drf_serializers.UUIDField, OpenApiTypes.UUID),
            (drf_serializers.IntegerField, int),
            (drf_serializers.FloatField, float),
            (drf_serializers.BooleanField, bool),
        )
        openapi_type = next(
            (field_type for field_class, field_type in field_type_map if isinstance(value_field, field_class)),
            str,
        )
        options = {"type": openapi_type}

        if isinstance(value_field, drf_serializers.ChoiceField):
            options["enum"] = list(value_field.choices)
        if is_list:
            # form + explode 同时兼容标准重复参数；CSV 兼容方式由字段 help_text 补充说明。
            options.update(many=True, style="form", explode=True)
        return options

    def get_tags(self):
        # 尝试从 Resource 类获取 tags
        tags = super().get_tags()
        route = self._get_matched_route()
        if route:
            resource_tags = getattr(route.resource_class, 'tags', [])
            if resource_tags:
                return resource_tags
        return tags

    def get_summary(self):
        # 尝试从 Resource 类获取 name 作为 summary
        route = self._get_matched_route()
        if route:
            name = getattr(route.resource_class, 'openapi_summary', None) or getattr(route.resource_class, 'name', None)
            if name:
                return str(name)
        return super().get_summary()

    def get_description(self):
        # 尝试从 Resource 类获取 docstring 作为 description
        route = self._get_matched_route()
        if route:
            doc = getattr(route.resource_class, 'openapi_description', None) or route.resource_class.__doc__
            if doc:
                return inspect.cleandoc(str(doc))
        return super().get_description()


class MCPToolAutoSchema(BKResourceAutoSchema):
    """MCP 工具 OpenAPI 契约基类：固定 operationId 并内联 Pydantic 请求/响应 schema。

    子类声明四张表即可获得与日志工具一致的稳定契约：
    - ``_OPERATION_IDS``：endpoint -> MCP 工具名（同步 definition.yaml 的 resource_names）
    - ``_PYDANTIC_MODELS``：endpoint -> (请求模型, 响应模型)
    - ``_ERROR_STATUS_CODES``：声明的错误响应状态码集合
    - ``_ERROR_CODE_DESCRIPTION``：错误信封中 code 字段的领域错误码说明
    """

    _OPERATION_IDS: Dict[str, str] = {}
    _PYDANTIC_MODELS: Dict[str, tuple] = {}
    _ERROR_STATUS_CODES: tuple = ()
    _ERROR_CODE_DESCRIPTION: str = ""
    # 错误信封中可选 errors 诊断字段的说明；子类按领域覆盖。
    _ERRORS_FIELD_DESCRIPTION: str = "可选诊断信息，不回显 SQL 或字段值；工具分支按 code 判断。"

    def get_operation_id(self):
        return self._OPERATION_IDS.get(self.view.action, super().get_operation_id())

    def get_response_serializers(self):
        if self.view.action in self._PYDANTIC_MODELS:
            return {200: OpenApiTypes.OBJECT}
        return super().get_response_serializers()

    def get_operation(self, *args, **kwargs):
        """用领域 Pydantic schema 覆盖 MCP 工具的 OpenAPI body 与 data。"""

        operation = super().get_operation(*args, **kwargs)
        models = self._PYDANTIC_MODELS.get(self.view.action)
        if not models:
            return operation

        request_model, response_model = models
        request_schema = self._inline_pydantic_schema(request_model.model_json_schema(mode="validation"))
        response_schema = self._inline_pydantic_schema(response_model.model_json_schema(mode="serialization"))
        self._mark_model_dump_fields_required(response_schema)
        operation["requestBody"]["content"]["application/json"]["schema"] = request_schema
        operation["responses"]["200"]["content"]["application/json"]["schema"] = self._envelope_schema(response_schema)
        for status_code in self._ERROR_STATUS_CODES:
            operation["responses"][str(status_code)] = {
                "description": "平台标准错误响应",
                "content": {
                    "application/json": {
                        "schema": error_envelope_schema(
                            code_description=self._ERROR_CODE_DESCRIPTION,
                            errors_description=self._ERRORS_FIELD_DESCRIPTION,
                        )
                    }
                },
            }
        return operation

    @classmethod
    def _inline_pydantic_schema(
        cls, schema: Dict[str, Any], definitions: Dict[str, Any] | None = None
    ) -> Dict[str, Any]:
        """将工具的 Pydantic JSON Schema 转成 OpenAPI 3.0 Schema。"""
        definitions = definitions or schema.get("$defs", {})
        if "$ref" in schema:
            result = cls._inline_pydantic_schema(definitions[schema["$ref"].rsplit("/", 1)[-1]], definitions)
            siblings = {key: value for key, value in schema.items() if key != "$ref"}
            result.update(cls._inline_pydantic_schema(siblings, definitions))
            return result

        result: Dict[str, Any] = {}
        for key, value in schema.items():
            if key == "$defs":
                continue
            if key == "const":
                result["enum"] = [value]
                continue
            if (
                key in {"exclusiveMinimum", "exclusiveMaximum"}
                and isinstance(value, (int, float))
                and not isinstance(value, bool)
            ):
                result["minimum" if key == "exclusiveMinimum" else "maximum"] = value
                result[key] = True
                continue
            if key == "anyOf":
                non_null = [item for item in value if item.get("type") != "null"]
                if len(non_null) == 1 and len(non_null) != len(value):
                    result.update(cls._inline_pydantic_schema(non_null[0], definitions))
                    result["nullable"] = True
                else:
                    # anyOf 的分支可能重叠，例如整数同时属于 JSON Schema 的 integer
                    # 和 number；改成 oneOf 会让 OpenAPI 拒绝 Pydantic 接受的合法值。
                    result["anyOf"] = [cls._inline_pydantic_schema(item, definitions) for item in value]
                continue
            if isinstance(value, dict):
                result[key] = cls._inline_pydantic_schema(value, definitions)
            elif isinstance(value, list):
                result[key] = [
                    cls._inline_pydantic_schema(item, definitions) if isinstance(item, dict) else item for item in value
                ]
            else:
                result[key] = value
        return result

    @staticmethod
    def _envelope_schema(data_schema: Dict[str, Any]) -> Dict[str, Any]:
        """声明 UserAPIGWViewSet 实际渲染的标准成功响应。"""

        return {
            "type": "object",
            "required": ["result", "code", "message", "request_id", "trace_id", "data"],
            "properties": {
                "result": {"type": "boolean"},
                "code": {"type": "integer"},
                "message": {"type": "string", "nullable": True},
                "request_id": {"type": "string", "nullable": True},
                "trace_id": {"type": "string", "nullable": True},
                "data": data_schema,
            },
        }

    @classmethod
    def _mark_model_dump_fields_required(cls, schema: Dict[str, Any]) -> None:
        """Pydantic 的 model_dump 不省略默认值，响应 schema 也必须声明这些键。"""
        properties = schema.get("properties")
        if properties:
            schema["required"] = list(properties)
            for value in properties.values():
                cls._mark_model_dump_fields_required(value)
        if isinstance(schema.get("items"), dict):
            cls._mark_model_dump_fields_required(schema["items"])
