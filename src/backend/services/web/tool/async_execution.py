"""选择 API 工具执行模式，处理异步受理及基于加密快照的轮询。"""
import hashlib
import hmac
import json
import time
from copy import deepcopy
from datetime import timedelta
from urllib.parse import quote

import requests
from bkcrypto.constants import SymmetricCipherType, SymmetricMode
from bkcrypto.contrib.django.ciphers import get_symmetric_cipher
from blueapps.utils.logger import logger
from django.conf import settings
from django.utils import timezone
from django.utils.translation import gettext

from core.exceptions import ApiResultError
from core.redacted_log import redact_free_text
from core.sensitive import REDACTED, redact_secrets, scrub
from services.web.tool.constants import (
    ApiConfig,
    ApiDebugStage,
    ApiPollingParameterSource,
    ApiPollResponse,
    ApiToolTrialConfig,
    ApiVariablePosition,
    IEOPAuthItem,
    ToolExecutionMode,
    ToolExecutionStatus,
    ToolExecutionTaskType,
    api_request_origin,
)
from services.web.tool.executions import (
    PendingAttachments,
    create_execution,
    execute_sync,
    finish_execution,
)
from services.web.tool.executor.auth import AuthHandlerFactory
from services.web.tool.executor.http_response import (
    ApiHttpPayloadError,
    parse_http_payload,
)
from services.web.tool.executor.tool import ApiToolExecutor
from services.web.tool.models import ToolExecution

_POLL_CREDENTIAL_FIELDS = {
    "access_token",
    "api_key",
    "api_secret",
    "app_secret",
    "auth_token",
    "authorization",
    "bk_app_secret",
    "client_secret",
    "id_token",
    "passwd",
    "password",
    "private_key",
    "proxy-authorization",
    "refresh_token",
    "secret_key",
    "signature",
    "token",
    "x-api-key",
    "x-bkapi-authorization",
}


def _poll_cipher():
    if not settings.SECRET_KEY:
        raise ValueError("Missing application key")
    key = hmac.new(settings.SECRET_KEY.encode("utf-8"), b"bk-audit/api-tool/poll-snapshot/v1", hashlib.sha256).digest()[
        :16
    ]
    return get_symmetric_cipher(
        cipher_type=SymmetricCipherType.AES.value, common={"key": key, "mode": SymmetricMode.GCM, "iv_size": 12}
    )


def _path_value(value, path):
    for part in path.split("."):
        if isinstance(value, dict):
            value = value.get(part)
        elif isinstance(value, list) and part.isdecimal() and int(part) < len(value):
            value = value[int(part)]
        else:
            return None
    return value


def _request_parameter(values, position, name, value):
    if position == ApiVariablePosition.PATH:
        if type(value) not in (str, int) or not str(value) or str(value) in {".", ".."}:
            raise ValueError("Invalid path parameter")
        if "{" + name + "}" not in values["url"]:
            raise ValueError("Unknown path parameter")
        values["url"] = values["url"].replace("{" + name + "}", quote(str(value), safe=""))
    else:
        values["params" if position == ApiVariablePosition.QUERY else "json"][name] = value


def build_poll_request(api_config, poll_request, parameters, *, origin, operator):
    """Apply saved path, query and body values within the submit origin."""
    outputs = {"url": poll_request.url, "params": {}, "json": {}}
    for parameter in poll_request.parameters:
        if parameter.name not in parameters:
            raise ValueError("Missing poll parameter")
        _request_parameter(outputs, parameter.position, parameter.name, parameters[parameter.name])
    if "{" in outputs["url"] or "}" in outputs["url"] or api_request_origin(outputs["url"]) != tuple(origin):
        raise ValueError("Invalid polling origin")
    return _authenticate_poll(api_config, poll_request.method, outputs, operator)


def _authenticate_poll(api_config, method, outputs, operator):
    auth_config = api_config.auth_config
    if isinstance(auth_config, IEOPAuthItem) and not auth_config.config.operator:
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


def _poll_snapshot(config, payload, request, username):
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
        if value is None:
            raise ValueError("Missing value from submit response")
        values[(parameter.position, parameter.name)] = value

    origin = api_request_origin(request["url"])
    if api_request_origin(polling.poll_request.url) != origin:
        raise ValueError("Invalid polling origin")
    outputs = {"url": polling.poll_request.url, "params": {}, "json": {}}
    for (position, name), value in values.items():
        _request_parameter(outputs, position, name, value)
    if api_request_origin(outputs["url"]) != origin or "{" in outputs["url"] or "}" in outputs["url"]:
        raise ValueError("Invalid resolved origin")
    # 固化回执、已解析参数和认证上下文，后续 Worker 继续查询本次受理的任务。
    return {
        "api_config": config.api_config.model_dump(mode="json"),
        "origin": origin,
        "method": polling.poll_request.method,
        "poll_request": outputs,
        "operator": username,
        "upstream_id": upstream_id,
        "task_id_path": polling.task_id_path,
        "poll_response": polling.poll_response.model_dump(mode="json"),
        "interval": polling.poll_interval_seconds,
    }


def _async_response(execution, fallback):
    current = ToolExecution.objects.filter(pk=execution.pk).values_list("status", flat=True).first()
    return {"response_mode": ToolExecutionMode.ASYNC, "execution_id": execution.uid, "status": current or fallback}


def _configured_credentials(snapshot):
    config = snapshot.get("api_config", {}).get("auth_config", {}).get("config") or {}
    return {config[key] for key in ("bk_app_secret", "app_secret", "secret_id", "secret_key") if config.get(key)}


def _upstream_error(result, request, snapshot=None):
    error = result.get("error") if isinstance(result, dict) else None
    message = error.get("message") if isinstance(error, dict) else None
    if not isinstance(message, str) or not message.strip():
        return gettext("上游接口返回失败")
    credentials = list(request.get("headers", {}).values())
    for parameters in (request.get("params", {}), request.get("json", {})):
        credentials.extend(value for key, value in parameters.items() if "secret" in key.lower())
    if snapshot:
        credentials.append(str(snapshot["upstream_id"]))
        credentials.extend(sorted(_configured_credentials(snapshot), key=len, reverse=True))
    message = redact_free_text(scrub(message))
    for value in credentials:
        if isinstance(value, str) and value:
            message = message.replace(value, "***")
    return message[: settings.API_TOOL_EXECUTE_DEFAULT_MAX_RETURN_CHAR]


def execute_api_tool(executor, params, *, namespace, tool_uid, username, scope, source, record_history):
    """根据调用方已校验的配置和范围执行 API 工具。"""
    options = dict(namespace=namespace, tool_uid=tool_uid, username=username, scope=scope, source=source)
    if executor.config.output_config.response_mode == ToolExecutionMode.ASYNC:
        # 异步轮询依赖持久化执行记录，只有同步执行支持关闭历史。
        return submit_async(executor, params, **options)
    return execute_sync(executor, params, record_history=record_history, **options)


def submit_async(executor, params, *, namespace, tool_uid, username, scope, source):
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
    try:
        body_deadline = time.monotonic() + timeout
        with executor.request_stream(request, timeout=timeout) as response:
            http_status = response.status_code
            payload = parse_http_payload(response, deadline=body_deadline)
        if not 200 <= http_status < 300:
            finish_execution(
                execution,
                ToolExecutionStatus.FAILED,
                message=_upstream_error(payload.result, request),
                expected=ToolExecutionStatus.SUBMITTING,
            )
            return _async_response(execution, ToolExecutionStatus.SUBMIT_UNKNOWN)
        snapshot = _poll_snapshot(executor.config, payload.result, request, username)
        encrypted = cipher.encrypt(json.dumps(snapshot, ensure_ascii=False, allow_nan=False))
    except Exception as error:
        logger.warning(
            "API tool submit receipt unavailable",
            extra={"execution_uid": str(execution.uid), "api_tool_stage": "submit", "error_type": type(error).__name__},
        )
        # 读取回执失败时远端可能已受理，重发有创建第二个任务的风险。
        finish_execution(
            execution,
            ToolExecutionStatus.SUBMIT_UNKNOWN,
            message=gettext("没有取得可用于轮询的受理回执"),
            expected=ToolExecutionStatus.SUBMITTING,
        )
        return _async_response(execution, ToolExecutionStatus.SUBMIT_UNKNOWN)

    accepted_at = timezone.now()
    # 扫描若已收敛为提交未知，迟到的回执不能使记录重新进入轮询。
    ToolExecution.objects.filter(pk=execution.pk, status=ToolExecutionStatus.SUBMITTING).update(
        status=ToolExecutionStatus.PROCESSING,
        updated_at=accepted_at,
        next_poll_at=min(deadline_at, accepted_at + timedelta(seconds=snapshot["interval"])),
        context_data={**execution.context_data, "poll_snapshot": encrypted},
    )
    return _async_response(execution, ToolExecutionStatus.SUBMIT_UNKNOWN)


def _retryable_http(http_status, result, rules):
    error = result.get("error") if isinstance(result, dict) else None
    if not isinstance(error, dict):
        return False
    details = error.get("details")
    detail_codes = (
        {str(item.get("code")) for item in details if isinstance(item, dict)} if isinstance(details, list) else set()
    )
    return any(
        http_status == rule.http_status
        and str(error.get("code")) == rule.error_code
        and (rule.detail_code is None or rule.detail_code in detail_codes)
        for rule in rules.retryable_errors
    )


def _finish_poll_timeout(execution):
    if finish_execution(execution, ToolExecutionStatus.TIMED_OUT, message=gettext("等待上游任务超时")):
        logger.info(
            "API tool poll deadline exceeded",
            extra={"execution_uid": str(execution.uid), "api_tool_stage": "poll", "outcome": "timed_out"},
        )


def _retry_poll(execution, snapshot, stage):
    now = timezone.now()
    if now >= execution.deadline_at:
        _finish_poll_timeout(execution)
        return
    context = {**execution.context_data, "last_poll": stage}
    ToolExecution.objects.filter(pk=execution.pk, status=ToolExecutionStatus.PROCESSING).update(
        context_data=context,
        next_poll_at=min(execution.deadline_at, now + timedelta(seconds=snapshot["interval"])),
        updated_at=now,
    )
    logger.info(
        "API tool poll remains pending",
        extra={"execution_uid": str(execution.uid), "api_tool_stage": "poll", "outcome": stage},
    )


def _public_poll_result(payload, rules, snapshot, request):
    """落库前去掉明确的传输回显和凭据，保留相似命名的业务字段。"""

    def resolved_path(path):
        value = payload
        parts = []
        for part in path.split("."):
            # 数组索引用整数比较，保留数字字典键的原始拼写。
            parts.append(int(part) if isinstance(value, list) and part.isdecimal() else part)
            value = _path_value(value, part)
        return tuple(parts)

    selected_path = resolved_path(rules.result_path) if rules.result_path else ()
    id_path = resolved_path(snapshot["task_id_path"])
    status_path = () if selected_path else resolved_path(rules.status_path)
    upstream_id = str(snapshot["upstream_id"])
    task_keys = {"task_id", "upstream_id"}
    id_key = id_path[-1]
    # 通用主键、数字键和数组索引只在配置的绝对路径匹配。
    if isinstance(id_key, str) and id_key.lower() not in {"id", "uid"} and not id_key.isdecimal():
        task_keys.add(id_key.lower())

    auth_fields = {}
    credentials = _configured_credentials(snapshot)
    for location in ("headers", "params", "json"):
        for key, value in request.get(location, {}).items():
            name = key.lower()
            if location == "headers" or name in _POLL_CREDENTIAL_FIELDS:
                auth_fields.setdefault(name, []).append(value)
            if name in _POLL_CREDENTIAL_FIELDS and isinstance(value, str) and value:
                credentials.add(value)

    omitted = object()

    def public_value(path, value):
        key = path[-1].lower() if path and isinstance(path[-1], str) else None
        if (
            (path and path == status_path)
            or ((path == id_path or key in task_keys) and type(value) in (str, int) and str(value) == upstream_id)
            or any(type(value) is type(secret) and value == secret for secret in auth_fields.get(key, []))
        ):
            return omitted
        if key in _POLL_CREDENTIAL_FIELDS or (isinstance(value, str) and value in credentials):
            return REDACTED
        return scrub(value) if isinstance(value, str) else value

    selected = _path_value(payload, rules.result_path) if selected_path else payload
    selected = public_value(selected_path, selected)
    if selected is omitted:
        return None
    output = deepcopy(selected)
    pending = [(output, selected_path)]
    while pending:
        value, path = pending.pop()
        if isinstance(value, dict):
            for key, item in list(value.items()):
                field_path = (*path, key)
                item = public_value(field_path, item)
                if item is omitted:
                    del value[key]
                else:
                    value[key] = item
                    pending.append((item, field_path))
        elif isinstance(value, list):
            for index, item in enumerate(value):
                field_path = (*path, index)
                item = public_value(field_path, item)
                value[index] = None if item is omitted else item
                if item is not omitted:
                    pending.append((item, field_path))
    return output


def poll_execution(execution_id):
    """单条执行锁减少重复请求，数据库决定此轮是否到期及可发布。"""
    now = timezone.now()
    execution = ToolExecution.objects.filter(
        pk=execution_id,
        task_type=ToolExecutionTaskType.API_TOOL,
        execution_mode=ToolExecutionMode.ASYNC,
        status=ToolExecutionStatus.PROCESSING,
        next_poll_at__lte=now,
    ).first()
    if execution is None:
        return
    if execution.deadline_at is None or now >= execution.deadline_at:
        _finish_poll_timeout(execution)
        return
    try:
        snapshot = json.loads(_poll_cipher().decrypt(execution.context_data["poll_snapshot"]))
        api_config = ApiConfig.model_validate(snapshot["api_config"])
        outputs = snapshot["poll_request"]
        if api_request_origin(outputs["url"]) != tuple(snapshot["origin"]):
            raise ValueError("Invalid polling origin")
        request = _authenticate_poll(api_config, snapshot["method"], outputs, snapshot["operator"])
        rules = ApiPollResponse.model_validate(snapshot["poll_response"])
    except Exception as error:
        logger.warning(
            "Protected API poll snapshot unavailable",
            extra={
                "execution_uid": str(execution.uid),
                "api_tool_stage": "poll_snapshot",
                "error_type": type(error).__name__,
            },
        )
        finish_execution(execution, ToolExecutionStatus.FAILED, message=gettext("无法读取本次任务的轮询配置"))
        return

    pending = PendingAttachments(lambda: execution)
    published = False
    remaining = (execution.deadline_at - timezone.now()).total_seconds()
    if remaining <= 0:
        _finish_poll_timeout(execution)
        return
    try:
        timeout = min(remaining, settings.API_TOOL_POLL_HTTP_TIMEOUT)
        body_deadline = time.monotonic() + timeout
        with ApiToolExecutor.request_stream(request, timeout=timeout) as response:
            http_status = response.status_code
            payload = parse_http_payload(response, on_file=pending.add, deadline=body_deadline)
        if timezone.now() >= execution.deadline_at:
            _finish_poll_timeout(execution)
            return
        if not 200 <= http_status < 300:
            if _retryable_http(http_status, payload.result, rules):
                _retry_poll(execution, snapshot, "retryable_upstream_error")
            else:
                finish_execution(
                    execution, ToolExecutionStatus.FAILED, message=_upstream_error(payload.result, request, snapshot)
                )
            return
        value = _path_value(payload.result, rules.status_path)
        upstream_status = str(value) if value is not None else None
        if pending.pending or upstream_status in rules.success_values:
            result = _public_poll_result(payload.result, rules, snapshot, request)
            published = finish_execution(
                execution, ToolExecutionStatus.SUCCEEDED, result=result, pending_files=pending, result_kind=payload.kind
            )
        elif upstream_status in rules.failure_values or payload.kind is None:
            finish_execution(
                execution, ToolExecutionStatus.FAILED, message=_upstream_error(payload.result, request, snapshot)
            )
        else:
            _retry_poll(execution, snapshot, "processing")
    except requests.RequestException:
        _retry_poll(execution, snapshot, "transport_interrupted")
    except ApiHttpPayloadError as error:
        if error.retryable:
            _retry_poll(execution, snapshot, "result_interrupted")
        else:
            finish_execution(execution, ToolExecutionStatus.FAILED, message=str(error))
    finally:
        if not published:
            # 未完整读取、结果发布失败或其他 Worker 已发布时，只删除本轮上传的对象。
            pending.discard()


def execute_debug_trial(config, params, stage, username):
    """Run one draft probe and return only result samples and file metadata."""
    if stage == ApiDebugStage.SUBMIT:
        # A submitted draft can lack output and pagination configuration.
        executor = ApiToolExecutor({**config, "output_config": {"enable_grouping": False}})
        request = executor.prepare_request(params)
    else:
        trial = ApiToolTrialConfig.model_validate(config)
        try:
            request = build_poll_request(
                trial.api_config,
                trial.output_config.polling.poll_request,
                params["poll_params"],
                origin=api_request_origin(trial.api_config.url),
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
        "result": redact_secrets(payload.result),
        "attachments": payload.attachments,
    }
