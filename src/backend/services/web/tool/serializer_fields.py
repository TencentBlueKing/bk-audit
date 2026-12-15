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


def parse_api_tool_config(config, model):
    """各阶段只校验所需的模型，统一向表单返回字段路径和原因。"""
    try:
        return model.model_validate(config)
    except PydanticValidationError as exc:
        errors = {}
        for error in exc.errors(include_input=False, include_url=False):
            path = ".".join(map(str, error["loc"]))
            # Pydantic 的联合类型报错会把提交的标签值直接拼进消息，即使关闭了 input。
            if error["type"] in ("union_tag_invalid", "union_tag_not_found"):
                field = error["ctx"]["discriminator"].strip("'")
                errors[f"{path}.{field}"] = "请指定支持的类型。"
            else:
                errors[path or "config"] = error["msg"]
        raise serializers.ValidationError({"config": errors}) from None


def validate_api_tool_config(config):
    """保存时补齐协议默认值，试调保留前端草稿。"""
    return parse_api_tool_config(config, ApiToolConfig).model_dump(mode="json")


class ToolManagementRequestSerializer(serializers.Serializer):
    """管理入口与场景工具保存共用 scene_id，页面浏览范围不参与管理鉴权。"""

    scene_id = serializers.IntegerField(required=False, min_value=1, help_text="场景管理必填所属场景 ID，平台管理省略。")
