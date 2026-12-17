"""API 工具的历史输入与排查快照。业务结果保持三方 JSON 原有结构。"""

import json
from typing import Any, Literal
from urllib.parse import urlsplit

from django.conf import settings
from pydantic import BaseModel, Field

from services.web.tool.constants import ApiResultKind
from services.web.tool.executor.response_projection import public_result


class ExecutionInputItem(BaseModel):
    raw_name: str = Field(description="工具输入变量名")
    display_name: str = Field(description="执行时的字段展示名")
    hidden: bool = Field(description="隐藏字段仅保留名称，不记录值")
    refillable: bool = Field(description="是否允许从历史回填")
    value: Any = Field(default=None, description="执行时的组件原值")


class ExecutionInputData(BaseModel):
    summary: list[ExecutionInputItem] = Field(description="按配置顺序记录已填写的条件")


class ApiExchange(BaseModel):
    """单次调用的排查信息。请求只允许后台查看，响应通过详情接口按白名单返回。"""

    request: dict | None = Field(None, description="认证处理后的请求参数，不含请求头和凭据")
    http_status: int | None = Field(None, description="已取得的上游 HTTP 状态码")
    response: Any = Field(None, description="去除凭据回显后的上游 JSON，不包含附件正文")
    response_bytes: int | None = Field(None, description="解析前 JSON 正文字节数")
    response_truncated: bool = Field(False, description="超出排查预算时省略整个响应正文")
    error_type: str | None = Field(None, description="本地异常类型，不保存异常原文")
    outcome: str | None = Field(None, description="本次轮询继续等待的原因")


class ApiExecutionContext(BaseModel):
    """仅写入本次变更的字段，历史记录缺少可选字段时沿用默认行为。"""

    history_visible: bool = Field(True, description="默认展示在历史列表中。翻页产生的附件归属记录设为 false")
    result_kind: ApiResultKind | None = Field(None, description="成功样例的产物类型")
    poll_snapshot: str | None = Field(None, description="加密的受理回执和轮询配置")
    poll_dispatch: dict | None = Field(None, description="当前派发租约及令牌")
    submit: ApiExchange | None = Field(None, description="同步请求或异步提交")
    poll: ApiExchange | None = Field(None, description="仅保留最近一次轮询")


def _size(value):
    # 按 JSONField 的序列化口径复核，转义后的存储大小可能超过原始 HTTP 字节数。
    return len(json.dumps(value, allow_nan=False))


def record_exchange(
    execution,
    stage: Literal["submit", "poll"],
    request,
    auth_config,
    status,
    payload=None,
    *,
    error=None,
    task_id=None,
    task_id_path=None,
):
    """只更新内存，随状态转换一起落库。优先保留响应，避免大结果再复制一份。"""
    if execution is None:
        return
    # 读体成功后仍可能解析回执或状态失败，此时保留本次收到的原始业务字段。
    if error is not None and stage in execution.context_data:
        execution.context_data[stage]["error_type"] = type(error).__name__
        return
    exchange = ApiExchange(http_status=status)
    if error is not None:
        exchange.error_type = type(error).__name__
    budget = settings.API_TOOL_EXCHANGE_MAX_BYTES
    identifiers = (task_id,) if isinstance(task_id, str) and task_id else ()

    def protect(value, *, id_path=None):
        return public_result(
            value, request, auth_config, identifiers=identifiers, diagnostic=True, task_id_path=id_path
        )

    try:
        if payload is not None and payload.json_bytes is not None:
            exchange.response_bytes = payload.json_bytes
            if payload.json_bytes <= budget:
                response = protect(payload.result, id_path=task_id_path)
                size = _size(response)
                if size <= budget:
                    exchange.response = response
                    budget -= size
            exchange.response_truncated = "response" not in exchange.model_fields_set

        # 不复制认证头、URL 内联查询串或用户信息。轮询实际地址可能带有上游任务 ID。
        params = {key: request[key] for key in ("method", "params", "json") if key in request}
        if stage == "submit":
            url = urlsplit(request["url"])
            if url.username is None:
                params["url"] = url._replace(query="", fragment="").geturl()
        if _size(params) <= budget:
            protected = protect(params)
            if _size(protected) <= budget:
                exchange.request = protected
    except (ValueError, TypeError, RecursionError, OverflowError):
        # 三方返回可能含非有限数或过深结构。排查副本不能改变业务执行的成败。
        exchange.error_type = "SnapshotSerializationError"
    execution.context_data.update(ApiExecutionContext(**{stage: exchange}).model_dump(exclude_unset=True))


def upstream_response(context):
    """只投影公开字段，防止将后台请求、加密快照或派发租约透传给客户端。"""
    fields = {"http_status", "response", "response_bytes", "response_truncated"}
    return {
        stage: {key: value for key, value in context[stage].items() if key in fields}
        for stage in ("submit", "poll")
        if stage in context
    }
