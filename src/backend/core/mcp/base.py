"""用户态 MCP 工具共用的请求边界、Pydantic 校验和响应预算。"""

import json
from collections.abc import Mapping
from functools import wraps

from django.conf import settings
from pydantic import BaseModel, ConfigDict, ValidationError
from rest_framework import serializers


class MCPRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")


def check_limit(value: int, setting_name: str, default: int = 10000):
    limit = getattr(settings, setting_name, default)
    if limit and value > limit:
        raise ValueError("请求数量超过服务限制，请缩小查询范围")


def check_response_size(data, exception_class):
    """仅计算实际返回的业务 data，按未转义中文的 UTF-8 JSON 字节计。"""
    limit = getattr(settings, "MCP_MAX_RESPONSE_BYTES", 3 * 1024 * 1024)
    if limit and len(json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()) > limit:
        raise exception_class()


def reject_body_namespace(view_func):
    @wraps(view_func)
    def wrapper(view, request, *args, **kwargs):
        if not isinstance(request.data, Mapping) or "namespace" in request.data:
            raise serializers.ValidationError("请求体必须为 JSON 对象，且不能指定 namespace。")
        # ResourceViewSet 的异步分支不会保留本次调用的用户身份。
        if "HTTP_X_ASYNC_TASK" in request.META:
            raise serializers.ValidationError("用户态工具仅支持同步调用。")
        return view_func(view, request, *args, **kwargs)

    return wrapper


class MCPRequestSerializer(serializers.Serializer):
    model: type[BaseModel]
    invalid_request = None

    def to_internal_value(self, data):
        try:
            return {"params": self.model.model_validate(data)}
        except (ValidationError, serializers.ValidationError) as exc:
            if self.invalid_request:
                raise self.invalid_request() from exc
            # 不向用户回显请求值或校验器内部信息。
            raise serializers.ValidationError({"body": ["请求参数不合法，请检查字段、类型和取值范围。"]}) from exc


class MCPResponseSerializer(serializers.Serializer):
    model: type[BaseModel]

    def to_internal_value(self, data):
        # 投影中省略的字段与显式 null 的含义不同。
        return self.model.model_validate(data).model_dump(mode="json", exclude_unset=True)
