# -*- coding: utf-8 -*-

from drf_spectacular.contrib.pydantic import PydanticExtension
from drf_spectacular.plumbing import ResolvedComponent
from drf_spectacular.settings import spectacular_settings
from drf_spectacular.types import OpenApiTypes

from core.utils.spectacular import BKResourceAutoSchema


class ApiToolConfigurationOpenApiExtension(PydanticExtension):
    """将本次 API 工具配置的可空字段转换为 OpenAPI 3.0 形状。"""

    target_class = "services.web.tool.constants.ApiToolRequestConfig"
    match_subclasses = True
    priority = 1

    _CONFIG_COMPONENTS = (
        "ApiDynamicSelectInputVariable",
        "ApiOutputConfiguration",
        "ApiPollResponse",
        "ApiPollRetryableError",
        "ApiPollingParameter",
        "ApiResultSchema",
        "ApiTrialOutputConfig",
        "ApiTrialPollingConfig",
    )

    def map_serializer(self, auto_schema, direction):
        schema = super().map_serializer(auto_schema, direction)
        if not spectacular_settings.OAS_VERSION.startswith("3.0"):
            return schema

        self._allow_null_fields(schema)
        for name in self._CONFIG_COMPONENTS:
            try:
                component = auto_schema.registry[name, ResolvedComponent.SCHEMA]
            except KeyError:
                # 完整配置与试调草稿会注册不同的子模型。
                continue
            self._allow_null_fields(component.schema)
        return schema

    @staticmethod
    def _allow_null_fields(schema):
        for field in schema.get("properties", {}).values():
            alternatives = field.get("anyOf", [])
            concrete = [alternative for alternative in alternatives if alternative.get("type") != "null"]
            if len(concrete) == len(alternatives):
                continue
            if len(concrete) == 1 and "type" in concrete[0] and "enum" not in concrete[0]:
                field.pop("anyOf")
                field.update(concrete[0], nullable=True)
            else:
                # nullable 需要同层的 type。独立的空值分支保留引用和其他类型的限制。
                field["anyOf"] = [*concrete, {"type": "string", "nullable": True, "enum": [None]}]


class ToolExecutionAutoSchema(BKResourceAutoSchema):
    """描述工具执行的 HTTP 错误及文件响应。"""

    def get_response_serializers(self):
        route = self._get_matched_route()
        if route and route.pk_field == "attachment_id":
            return {(200, "application/octet-stream"): OpenApiTypes.BINARY}
        return super().get_response_serializers()

    def get_operation(self, *args, **kwargs):
        operation = super().get_operation(*args, **kwargs)
        if self.view.action not in self.view.execution_contract_actions:
            return operation
        operation["responses"].update(
            {
                code: {
                    "description": description,
                    "content": {"application/json": {"schema": self._error_envelope_schema()}},
                }
                for code, description in {
                    "400": "请求参数无效",
                    "403": "需要登录或当前用户没有访问权限",
                    "404": "工具、执行记录、文件或数据源不存在或不可见",
                    "501": "框架阶段已声明协议，运行服务尚未开放",
                }.items()
            }
        )
        route = self._get_matched_route()
        if route and route.pk_field == "attachment_id":
            operation["responses"]["500"] = {
                "description": "读取或校验已授权的附件失败",
                "content": {"application/json": {"schema": self._error_envelope_schema()}},
            }
            response = operation["responses"]["200"]
            response["description"] = "鉴权后的文件字节流，Content-Type 根据实际文件设置"
            response["headers"] = {
                "Content-Disposition": {
                    "description": "inline 或 attachment，含安全编码的文件名",
                    "schema": {"type": "string"},
                },
                "Content-Type": {"description": "实际文件媒体类型", "schema": {"type": "string"}},
            }
            for parameter in operation.get("parameters", []):
                if parameter["name"] == "disposition":
                    parameter["schema"]["default"] = "attachment"
        return operation
