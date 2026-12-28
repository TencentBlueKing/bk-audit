"""选择 API 工具执行模式，处理异步受理及基于加密快照的轮询。"""
import hashlib
import hmac
import json
import time
from datetime import timedelta
from typing import Any

import requests
from billiard.exceptions import SoftTimeLimitExceeded
from bkcrypto.constants import SymmetricCipherType, SymmetricMode
from bkcrypto.contrib.django.ciphers import get_symmetric_cipher
from bkcrypto.symmetric.ciphers import SymmetricCipher
from blueapps.utils.logger import logger
from django.conf import settings
from django.utils import timezone
from django.utils.translation import gettext

from core.exceptions import ApiResultError
from core.utils.tool_errors import upstream_error, upstream_failed
from services.web.common.scope_permission import ScopeContext
from services.web.tool.constants import (
    INVALID_POLL_PATH_MESSAGE,
    ApiConfig,
    ApiDebugStage,
    ApiPollingParameterSource,
    ApiPollRequest,
    ApiPollResponse,
    ApiResultKind,
    ApiToolConfig,
    ApiToolTrialConfig,
    ApiVariablePosition,
    IEOPAuthItem,
    ToolExecutionMode,
    ToolExecutionStatus,
    ToolTypeEnum,
    api_request_origin,
    encode_api_path_parameter,
    is_valid_poll_path_value,
)
from services.web.tool.execution_context import record_exchange
from services.web.tool.execution_state import (
    accept_submission,
    dispatched_poll,
    finish_execution,
    reschedule_poll,
)
from services.web.tool.executions import (
    PendingAttachments,
    create_execution,
    execute_sync,
)
from services.web.tool.executor.auth import AuthHandlerFactory
from services.web.tool.executor.http_response import (
    ApiHttpPayload,
    ApiHttpPayloadError,
    parse_http_payload,
)
from services.web.tool.executor.model import APIToolExecuteParams
from services.web.tool.executor.tool import ApiToolExecutor
from services.web.tool.models import ToolExecution
from services.web.tool.observability import report_execution_stage
from services.web.tool.protocol import ExecutionProtocol


def _poll_cipher() -> SymmetricCipher:
    """复用应用密钥，使用用途标签派生快照专用密钥。"""
    if not settings.SECRET_KEY:
        raise ValueError("Missing application key")
    key = hmac.new(settings.SECRET_KEY.encode("utf-8"), b"bk-audit/api-tool/poll-snapshot/v1", hashlib.sha256).digest()[
        :16
    ]
    return get_symmetric_cipher(
        cipher_type=SymmetricCipherType.AES.value, common={"key": key, "mode": SymmetricMode.GCM, "iv_size": 12}
    )


_MISSING = object()


def _path_value(value: Any, path: str) -> Any:
    """按点分路径读取上游 JSON。字段缺失与字段值为 null 的业务含义不同。"""
    for part in path.split("."):
        if isinstance(value, dict):
            value = value.get(part, _MISSING)
        elif isinstance(value, list) and part.isdecimal() and int(part) < len(value):
            value = value[int(part)]
        else:
            return _MISSING
    return value


def _request_parameter(values: dict, position: ApiVariablePosition, name: str, value: Any) -> None:
    if position == ApiVariablePosition.PATH:
        if not is_valid_poll_path_value(value):
            raise ValueError(str(INVALID_POLL_PATH_MESSAGE))
        if "{" + name + "}" not in values["url"]:
            raise ValueError("Unknown path parameter")
        values["url"] = values["url"].replace("{" + name + "}", encode_api_path_parameter(value))
    else:
        values["params" if position == ApiVariablePosition.QUERY else "json"][name] = value


def _poll_request_parameters(poll_request: ApiPollRequest, parameters: dict, origin: tuple) -> dict:
    """试调和正式轮询从同一组位置与名称构造请求，认证只发往提交接口的来源。"""
    if api_request_origin(poll_request.url) != tuple(origin):
        raise ValueError("Invalid polling origin")
    outputs = {"url": poll_request.url, "params": {}, "json": {}}
    for parameter in poll_request.parameters:
        key = (parameter.position, parameter.name)
        if key not in parameters or parameters[key] is None or parameters[key] is _MISSING:
            raise ValueError("Missing poll parameter")
        _request_parameter(outputs, *key, parameters[key])
    if "{" in outputs["url"] or "}" in outputs["url"] or api_request_origin(outputs["url"]) != tuple(origin):
        raise ValueError("Invalid polling origin")
    return outputs


def build_poll_request(
    api_config: ApiConfig, poll_request: ApiPollRequest, parameters: dict, *, origin: tuple, operator: str
) -> dict:
    outputs = _poll_request_parameters(poll_request, parameters, origin)
    return _authenticate_poll(api_config, poll_request.method, outputs, operator)


def _authenticate_poll(api_config: ApiConfig, method: str, outputs: dict, operator: str) -> dict:
    """每次发送前重新生成认证头，避免在长任务中复用已过期的签名。"""
    auth_config = api_config.auth_config
    if isinstance(auth_config, IEOPAuthItem) and not auth_config.config.operator:
        # Worker 无 Web 请求上下文，未显式配置 operator 时用提交人的身份重新签名。
        auth_config = auth_config.model_copy(
            update={"config": auth_config.config.model_copy(update={"operator": operator})}
        )
    headers = {header.key: header.value for header in api_config.headers}
    handler = AuthHandlerFactory.get_handler(auth_config, url=outputs["url"], method=method)
    handler.apply_auth(headers, body=outputs["json"], query_params=outputs["params"], url=outputs["url"])
    return {
        "method": str(method).lower(),
        "headers": headers,
        **{key: value for key, value in outputs.items() if value},
    }


def _poll_snapshot(config: ApiToolConfig, payload: Any, request: dict, username: str) -> dict:
    """提交时固定任务标识、映射结果和认证配置，编辑工具不会改变在途任务。

    payload 是上游提交回包的 JSON 值。快照包含认证信息，由调用方加密后写入执行记录。
    """
    polling = config.output_config.polling
    upstream_id = _path_value(payload, polling.task_id_path) if polling else None
    if type(upstream_id) not in (str, int) or not str(upstream_id).strip():
        raise ValueError("Missing upstream identifier")
    values = {}
    for parameter in polling.poll_request.parameters:
        if parameter.source == ApiPollingParameterSource.TASK_ID:
            value = upstream_id
        elif parameter.source == ApiPollingParameterSource.LITERAL:
            value = parameter.value
        else:
            value = _path_value(payload, parameter.path)
        values[(parameter.position, parameter.name)] = value

    origin = api_request_origin(request["url"])
    outputs = _poll_request_parameters(polling.poll_request, values, origin)
    # 固化回执、已解析参数和认证上下文，后续 Worker 继续查询本次受理的任务。
    return {
        "api_config": config.api_config.model_dump(mode="json"),
        "origin": origin,
        "method": polling.poll_request.method,
        "poll_request": outputs,
        "operator": username,
        "poll_response": polling.poll_response.model_dump(mode="json"),
        "interval": polling.poll_interval_seconds,
    }


def _async_response(execution: ToolExecution, fallback: ToolExecutionStatus) -> dict:
    # 提交线程与到期扫描可能同时写入，回包读数据库已经确认的状态。
    status, message = ToolExecution.objects.filter(pk=execution.pk).values_list("status", "message").first() or (
        fallback,
        "",
    )
    if status in (ToolExecutionStatus.SUBMITTING, ToolExecutionStatus.PROCESSING):
        message = ""
    return {
        "response_mode": ToolExecutionMode.ASYNC,
        "execution_id": execution.uid,
        "status": status,
        "message": message,
    }


def execute_api_tool(
    executor: ApiToolExecutor,
    params: dict | APIToolExecuteParams,
    *,
    namespace: str,
    tool_uid: str,
    username: str,
    scope: ScopeContext | None,
    source: str,
    record_history: bool,
    protocol: ExecutionProtocol | None = None
) -> dict:
    """根据调用方已校验的配置和范围执行 API 工具。"""
    options = dict(namespace=namespace, tool_uid=tool_uid, username=username, scope=scope, source=source)
    if protocol is None:
        protocol = ExecutionProtocol.resolve(ToolTypeEnum.API, executor.config.model_dump(mode="json"), extended=True)
    if protocol == ExecutionProtocol.ASYNC:
        # 异步轮询依赖持久化执行记录，同步翻页可以省略历史记录。
        return submit_async(executor, params, **options)
    return execute_sync(executor, params, record_history=record_history, **options)


def submit_async(
    executor: ApiToolExecutor,
    params: dict | APIToolExecuteParams,
    *,
    namespace: str,
    tool_uid: str,
    username: str,
    scope: ScopeContext | None,
    source: str
) -> dict:
    """先持久化本地尝试，受理请求只发送一次。"""
    request = executor.prepare_request(params)
    try:
        # 轮询需要留存凭据和标识，发出请求前确认快照可加密。
        cipher = _poll_cipher()
        cipher.encrypt("{}")
    except Exception as error:
        logger.warning("API tool snapshot encryption unavailable: %s", type(error).__name__)
        raise ApiResultError(gettext("轮询请求快照无法加密")) from None
    now = timezone.now()
    timeout = settings.API_TOOL_SUBMIT_HTTP_TIMEOUT
    deadline_at = now + timedelta(minutes=executor.config.output_config.polling.timeout_minutes)
    # 提交进程失联时，扫描以提交预算加一个扫描周期为界，将记录收敛为提交未知。
    execution = create_execution(
        namespace=namespace,
        tool_uid=tool_uid,
        username=username,
        scope=scope,
        source=source,
        mode=ToolExecutionMode.ASYNC,
        config=executor.config,
        params=params,
        status=ToolExecutionStatus.SUBMITTING,
        next_poll_at=min(deadline_at, now + timedelta(seconds=timeout + settings.API_TOOL_POLL_SCAN_INTERVAL)),
        deadline_at=deadline_at,
    )
    auth_config = executor.config.api_config.auth_config.model_dump()
    stage = "request"
    http_status = None
    try:
        body_deadline = time.monotonic() + timeout
        with executor.request_stream(request, timeout=timeout) as response:
            http_status = response.status_code
            stage = "response"
            payload = parse_http_payload(response, deadline=body_deadline)
        record_exchange(execution, "submit", request, auth_config, http_status, payload)
        if upstream_failed(http_status, payload.result):
            finish_execution(
                execution,
                ToolExecutionStatus.FAILED,
                message=upstream_error(payload.result, http_status, "submit"),
                expected=ToolExecutionStatus.SUBMITTING,
            )
            return _async_response(execution, ToolExecutionStatus.SUBMIT_UNKNOWN)
        stage = "receipt"
        snapshot = _poll_snapshot(executor.config, payload.result, request, username)
        encrypted = cipher.encrypt(json.dumps(snapshot, ensure_ascii=False, allow_nan=False))
    except Exception as error:
        record_exchange(execution, "submit", request, auth_config, http_status, error=error)
        # 部署环境可能只索引日志正文，在正文保留可检索的阶段和异常类。
        logger.warning(
            "API tool submit receipt unavailable: execution_uid=%s stage=%s error_type=%s upstream_http_status=%s",
            execution.uid,
            stage,
            type(error).__name__,
            http_status if http_status is not None else "-",
            extra={"execution_uid": str(execution.uid), "api_tool_stage": "submit", "error_type": type(error).__name__},
        )
        # 读取回执失败时远端可能已受理，重发有创建第二个任务的风险。
        finish_execution(
            execution,
            ToolExecutionStatus.SUBMIT_UNKNOWN,
            expected=ToolExecutionStatus.SUBMITTING,
        )
        return _async_response(execution, ToolExecutionStatus.SUBMIT_UNKNOWN)

    accept_submission(execution, encrypted_snapshot=encrypted, interval=snapshot["interval"])
    return _async_response(execution, ToolExecutionStatus.SUBMIT_UNKNOWN)


def _finish_poll_failure(
    execution: ToolExecution,
    message: str,
    *,
    stage: str = "poll_outcome",
    outcome: str = "failed",
    error: Exception | None = None,
    http_status: int | None = None
) -> None:
    """只有成功写入终态的 Worker 才上报，避免重复投递导致重复计数。"""
    if not finish_execution(execution, ToolExecutionStatus.FAILED, message=message):
        return
    report_execution_stage(stage, outcome, using=execution._state.db)
    # 业务错误正文可能包含三方数据，日志只保留定位信息。
    logger.warning(
        "API tool poll failed",
        extra={
            "execution_uid": str(execution.uid),
            "api_tool_stage": stage,
            "outcome": outcome,
            "error_type": type(error).__name__ if error is not None else None,
            "upstream_http_status": http_status,
        },
    )


def _finish_poll_timeout(execution: ToolExecution, *, requested: bool = True) -> None:
    if finish_execution(execution, ToolExecutionStatus.TIMED_OUT, message=gettext("等待上游任务超时")):
        # 请求前已到期的任务只统计执行终态，与扫描收敛的口径一致。
        if requested:
            report_execution_stage("poll_outcome", "timed_out", using=execution._state.db)
        logger.info(
            "API tool poll deadline exceeded",
            extra={"execution_uid": str(execution.uid), "api_tool_stage": "poll", "outcome": "timed_out"},
        )


def _retry_poll(execution: ToolExecution, snapshot: dict, stage: str) -> None:
    """暂时不可用时只更新下次到期时间，由下一轮扫描查询同一个任务。"""
    now = timezone.now()
    if now >= execution.deadline_at:
        _finish_poll_timeout(execution)
        return
    if reschedule_poll(execution, now=now, interval=snapshot["interval"], stage=stage):
        report_execution_stage("poll_outcome", stage, using=execution._state.db)
        logger.info(
            "API tool poll remains pending",
            extra={
                "execution_uid": str(execution.uid),
                "api_tool_stage": "poll",
                "outcome": stage,
                "upstream_http_status": execution.context_data.get("poll", {}).get("http_status"),
            },
        )


def _poll_result(payload: Any, rules: ApiPollResponse) -> Any:
    """默认保留完整 JSON。已有工具显式选择了结果路径时才取子树。"""
    if not rules.result_path:
        return payload
    result = _path_value(payload, rules.result_path)
    if result is _MISSING:
        raise ApiHttpPayloadError(gettext("上游响应缺少配置的结果字段"))
    return result


def poll_execution(execution_id: int) -> None:
    """每次只查询一次已受理的任务，调度器负责后续派发。

    截止时间优先。明确的业务失败可以来自非 2xx 回包，查询中断则按原间隔继续。
    只有本轮成功写入终态才能发布附件，其他路径均需清理临时产物。
    """
    now = timezone.now()
    execution = dispatched_poll(execution_id, now)
    if execution is None:
        return
    if execution.deadline_at is None or now >= execution.deadline_at:
        _finish_poll_timeout(execution, requested=False)
        return
    try:
        snapshot = json.loads(_poll_cipher().decrypt(execution.context_data["poll_snapshot"]))
        api_config = ApiConfig.model_validate(snapshot["api_config"])
        outputs = snapshot["poll_request"]
        if api_request_origin(outputs["url"]) != tuple(snapshot["origin"]):
            raise ValueError("Invalid polling origin")
        request = _authenticate_poll(api_config, snapshot["method"], outputs, snapshot["operator"])
        rules = ApiPollResponse.model_validate(snapshot["poll_response"])
    except SoftTimeLimitExceeded:
        raise
    except Exception as error:
        _finish_poll_failure(execution, gettext("无法读取本次任务的轮询配置"), stage="snapshot_error", error=error)
        return

    pending = PendingAttachments(lambda: execution)
    published = False
    remaining = (execution.deadline_at - timezone.now()).total_seconds()
    if remaining <= 0:
        _finish_poll_timeout(execution, requested=False)
        return
    http_status = None
    auth_config = snapshot["api_config"]["auth_config"]

    # 在本轮收到响应前发生异常时，不沿用上一次轮询的正文。
    execution.context_data.pop("poll", None)

    def save_poll(payload: ApiHttpPayload | None = None, error: Exception | None = None) -> None:
        record_exchange(
            execution,
            "poll",
            request,
            auth_config,
            http_status,
            payload,
            error=error,
        )

    try:
        # HTTP 读体预算不能超过本地任务剩余寿命，读完后仍需复核截止时间再发布。
        timeout = min(remaining, settings.API_TOOL_POLL_HTTP_TIMEOUT)
        body_deadline = time.monotonic() + timeout
        with ApiToolExecutor.request_stream(request, timeout=timeout) as response:
            http_status = response.status_code
            payload = parse_http_payload(response, on_file=pending.add, deadline=body_deadline)
        save_poll(payload)
        if timezone.now() >= execution.deadline_at:
            _finish_poll_timeout(execution)
            return
        value = _path_value(payload.result, rules.status_path)
        upstream_status = str(value) if value is not None and value is not _MISSING else None
        # 查询接口的可用性与上游任务状态相互独立。错误响应也可能带有明确的任务失败状态。
        if upstream_status in rules.failure_values:
            _finish_poll_failure(
                execution,
                upstream_error(payload.result, http_status, "poll"),
                http_status=http_status,
            )
        elif (
            not 200 <= http_status < 300
            or payload.kind is None
            or (upstream_status is None and upstream_failed(http_status, payload.result))
        ):
            _retry_poll(execution, snapshot, "retryable_upstream_error")
        elif (
            upstream_status in rules.success_values
            or payload.kind == ApiResultKind.FILES
            or (payload.kind == ApiResultKind.MIXED and upstream_status is None)
        ):
            result = _poll_result(payload.result, rules) if payload.kind != ApiResultKind.FILES else None
            published = finish_execution(
                execution, ToolExecutionStatus.SUCCEEDED, result=result, pending_files=pending, result_kind=payload.kind
            )
            if published:
                report_execution_stage("poll_outcome", "succeeded", using=execution._state.db)
        elif upstream_status is None:
            raise ApiHttpPayloadError(gettext("上游 JSON 响应缺少配置的状态字段"))
        else:
            _retry_poll(execution, snapshot, "processing")
    except (SoftTimeLimitExceeded, requests.RequestException, ApiHttpPayloadError) as error:
        save_poll(error=error)
        if timezone.now() >= execution.deadline_at:
            _finish_poll_timeout(execution)
        elif isinstance(error, SoftTimeLimitExceeded):
            _retry_poll(execution, snapshot, "task_soft_timeout")
        elif isinstance(error, requests.RequestException):
            _retry_poll(execution, snapshot, "transport_interrupted")
        elif error.retryable:
            _retry_poll(execution, snapshot, "result_interrupted")
        else:
            _finish_poll_failure(execution, str(error), outcome="protocol_error", error=error, http_status=http_status)
    finally:
        if not published:
            # 未完整读取、结果发布失败或其他 Worker 已发布时，只删除本轮上传的对象。
            pending.discard()


def execute_debug_trial(config: dict, params: dict | APIToolExecuteParams, stage: ApiDebugStage, username: str) -> dict:
    """单步试调只采样响应字段和文件元数据，完整调试负责持久化产物。"""
    if stage == ApiDebugStage.SUBMIT:
        # 此时编辑器正在采样提交回包，尚未生成完整的输出及分页配置。
        executor = ApiToolExecutor({**config, "output_config": {"enable_grouping": False}})
        request = executor.prepare_request(params)
    else:
        trial = ApiToolTrialConfig.model_validate(config)
        api_config = trial.api_config
        values = {(item["position"], item["name"]): item["value"] for item in params["poll_params"]}
        try:
            request = build_poll_request(
                api_config,
                trial.output_config.polling.poll_request,
                values,
                origin=api_request_origin(api_config.url),
                operator=username,
            )
        except (ValueError, KeyError):
            raise ApiResultError(gettext("轮询试调参数无效")) from None
    timeout = settings.API_TOOL_SUBMIT_HTTP_TIMEOUT
    deadline = time.monotonic() + timeout
    try:
        with ApiToolExecutor.request_stream(request, timeout=timeout) as response:
            status_code = response.status_code
            payload = parse_http_payload(response, deadline=deadline)
    except requests.RequestException:
        raise ApiResultError(gettext("无法读取试调响应")) from None
    except ApiHttpPayloadError as error:
        raise ApiResultError(str(error)) from None
    return {
        "debug_stage": stage,
        "http_status": status_code,
        "result": payload.result,
        "attachments": payload.attachments,
    }
