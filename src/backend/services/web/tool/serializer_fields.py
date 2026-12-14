"""工具配置校验和 OpenAPI 共用的多态字段。"""

from drf_spectacular.serializers import PolymorphicProxySerializerExtension
from drf_spectacular.utils import PolymorphicProxySerializer
from pydantic import ValidationError as PydanticValidationError
from rest_framework import serializers

from services.web.tool.constants import ApiToolConfig


class ToolContractVariants(PolymorphicProxySerializer):
    """部分旧结果与扩展结果字段重合，文档接受任一可用形状。"""


class ToolContractVariantsExtension(PolymorphicProxySerializerExtension):
    target_class = ToolContractVariants

    def map_serializer(self, auto_schema, direction):
        return {"anyOf": super().map_serializer(auto_schema, direction)["oneOf"]}


def validate_api_tool_config(config):
    """在 Web 配置入口报告字段位置，不在报错中回显配置值。"""
    try:
        return ApiToolConfig.model_validate(config).model_dump(mode="json")
    except PydanticValidationError as exc:
        raise serializers.ValidationError(
            {
                "config": {
                    ".".join(map(str, error["loc"])) or "output_config": error["msg"]
                    for error in exc.errors(include_input=False, include_context=False, include_url=False)
                }
            }
        ) from exc
