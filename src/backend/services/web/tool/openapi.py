# -*- coding: utf-8 -*-

from drf_spectacular.contrib.pydantic import PydanticExtension
from drf_spectacular.plumbing import ResolvedComponent
from drf_spectacular.settings import spectacular_settings


class ApiToolConfigurationOpenApiExtension(PydanticExtension):
    """将本次 API 工具配置的可空字段转换为 OpenAPI 3.0 形状。"""

    target_class = "services.web.tool.constants.ApiToolRequestConfig"
    match_subclasses = True
    priority = 1

    _CONFIG_COMPONENTS = (
        "ApiDynamicSelectInputVariable",
        "ApiOutputConfiguration",
        "ApiPollResponse",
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
