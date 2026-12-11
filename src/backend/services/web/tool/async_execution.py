"""选择 API 工具执行模式，处理异步受理及基于加密快照的轮询。"""
import hashlib
import hmac
import json
import time
from datetime import timedelta

import requests
from billiard.exceptions import SoftTimeLimitExceeded
from bkcrypto.constants import SymmetricCipherType, SymmetricMode
from bkcrypto.contrib.django.ciphers import get_symmetric_cipher
from blueapps.utils.logger import logger
from django.conf import settings
from django.utils import timezone
from django.utils.translation import gettext
from werkzeug.http import parse_dict_header

from core.exceptions import ApiResultError
from core.redacted_log import redact_free_text
from core.sensitive import REDACTED, scrub
from services.web.tool.constants import (
    ApiAuthMethod,
    ApiConfig,
    ApiDebugStage,
    ApiPollingParameterSource,
    ApiPollResponse,
    ApiResultKind,
    ApiToolTrialConfig,
    ApiVariablePosition,
    IEOPAuthItem,
    ToolExecutionMode,
    ToolExecutionStatus,
    ToolTypeEnum,
    api_request_origin,
    encode_api_path_parameter,
    validate_poll_path_value,
)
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
    ApiHttpPayloadError,
    parse_http_payload,
)
from services.web.tool.executor.tool import ApiToolExecutor
from services.web.tool.models import ToolExecution
from services.web.tool.observability import report_execution_stage
from services.web.tool.protocol import ExecutionProtocol

_CREDENTIAL_FIELDS = {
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
_CREDENTIAL_HEADER_SUFFIXES = (
    "-access",
    "-api-key",
    "-auth",
    "-authorization",
    "-token",
    "-secret",
    "-secret-key",
    "-credential",
    "-certificate",
    "-signature",
)
_OMIT_RESPONSE_VALUE = object()


def _poll_cipher():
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


def _path_value(value, path):
    for part in path.split("."):
        if isinstance(value, dict):
            value = value.get(part, _MISSING)
        elif isinstance(value, list) and part.isdecimal() and int(part) < len(value):
            value = value[int(part)]
        else:
            return _MISSING
    return value


def _request_parameter(values, position, name, value):
    if position == ApiVariablePosition.PATH:
        validate_poll_path_value(value)
        if "{" + name + "}" not in values["url"]:
            raise ValueError("Unknown path parameter")
        values["url"] = values["url"].replace("{" + name + "}", encode_api_path_parameter(value))
    else:
        values["params" if position == ApiVariablePosition.QUERY else "json"][name] = value


def _poll_request_parameters(poll_request, parameters, origin):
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


def build_poll_request(api_config, poll_request, parameters, *, origin, operator):
    outputs = _poll_request_parameters(poll_request, parameters, origin)
    return _authenticate_poll(api_config, poll_request.method, outputs, operator)


def _authenticate_poll(api_config, method, outputs, operator):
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


def _poll_snapshot(config, payload, request, username):
    """受理时提取轮询所需字段，后续按本次快照查询原任务。"""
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
        "upstream_id": upstream_id,
        "task_id_path": polling.task_id_path,
        "poll_response": polling.poll_response.model_dump(mode="json"),
        "interval": polling.poll_interval_seconds,
    }


def _async_response(execution, fallback):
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


def _configured_credentials(auth_config):
    config = auth_config.get("config") or {}
    return {config[key] for key in ("bk_app_secret", "app_secret", "secret_id", "secret_key") if config.get(key)}


def _request_credentials(request, auth_config):
    """只记录实际发送的认证字段和值，避免按报告的业务字段名打码。"""
    fields = {}
    configured = _configured_credentials(auth_config)
    credentials = set(configured)
    ieop_fields = {"app_code", "operator"} if auth_config.get("method") == ApiAuthMethod.IEOP_AUTH else set()
    for location in ("headers", "params", "json"):
        for key, value in request.get(location, {}).items():
            name = key.lower()
            # 识别常用的自定义认证头，以及直接使用已知密钥的头。
            credential_field = name in _CREDENTIAL_FIELDS or (
                location == "headers"
                and (name.endswith(_CREDENTIAL_HEADER_SUFFIXES) or (isinstance(value, str) and value in configured))
            )
            if credential_field or name in ieop_fields:
                fields.setdefault(name, []).append(value)
            if credential_field and isinstance(value, str) and value:
                credentials.add(value)
                if location == "headers" and name == "authorization":
                    scheme, _, parameters = value.partition(" ")
                    if scheme.lower() in {"basic", "bearer"} and parameters:
                        credentials.add(parameters)
                    elif scheme.lower() == "signature":
                        signature = parse_dict_header(parameters).get("signature")
                        if signature:
                            credentials.add(signature)
    return fields, sorted(credentials, key=len, reverse=True)


def _matches_request_field(fields, key, value):
    return any(type(value) is type(sent) and value == sent for sent in fields.get(key, ()))


def _redact_credential_text(value, credentials):
    if value in credentials:
        return REDACTED
    # 额外值的子串替换有长度下限，短凭据仍可按完整值识别。
    return scrub(value, extra_values=credentials)


def _public_result(payload, request, auth_config, *, path=(), omit_transport=None):
    """统一保护响应中的请求凭据。试调保留字段形状，正式结果可省略传输字段。"""
    auth_fields, credentials = _request_credentials(request, auth_config)
    pending = []

    def project(value, path):
        if omit_transport is not None and omit_transport(path, value):
            return _OMIT_RESPONSE_VALUE
        key = path[-1].lower() if path and isinstance(path[-1], str) else None
        if _matches_request_field(auth_fields, key, value):
            return REDACTED if omit_transport is None else _OMIT_RESPONSE_VALUE
        if isinstance(value, str):
            return _redact_credential_text(value, credentials)
        if not isinstance(value, (dict, list)):
            return value
        projected = {} if isinstance(value, dict) else []
        pending.append((value, projected, path))
        return projected

    result = project(payload, path)
    # 用栈复制业务树，数组中被省略的位置保留 null，避免改变业务元素索引。
    while pending:
        value, projected, path = pending.pop()
        if isinstance(value, dict):
            for key, item in value.items():
                child = project(item, (*path, key))
                if child is not _OMIT_RESPONSE_VALUE:
                    projected[key] = child
        else:
            for index, item in enumerate(value):
                child = project(item, (*path, index))
                projected.append(None if child is _OMIT_RESPONSE_VALUE else child)
    return None if result is _OMIT_RESPONSE_VALUE else result


def _upstream_error(result, request, auth_config, upstream_id=None):
    """返回有长度限制的业务错误提示，移除本次请求中的敏感回显。"""
    error = result.get("error") if isinstance(result, dict) else None
    message = error.get("message") if isinstance(error, dict) else None
    if not isinstance(message, str) or not message.strip():
        message = (
            next(
                (
                    result[key]
                    for key in ("message", "detail", "msg")
                    if isinstance(result.get(key), str) and result[key].strip()
                ),
                None,
            )
            if isinstance(result, dict)
            else None
        )
    if not isinstance(message, str) or not message.strip():
        return gettext("上游接口返回失败")
    _, credentials = _request_credentials(request, auth_config)
    if upstream_id is not None:
        credentials.append(str(upstream_id))
    message = redact_free_text(_redact_credential_text(message, credentials))
    return message[: settings.API_TOOL_EXECUTE_DEFAULT_MAX_RETURN_CHAR]


def execute_api_tool(executor, params, *, namespace, tool_uid, username, scope, source, record_history, protocol=None):
    """根据调用方已校验的配置和范围执行 API 工具。"""
    options = dict(namespace=namespace, tool_uid=tool_uid, username=username, scope=scope, source=source)
    if protocol is None:
        protocol = ExecutionProtocol.resolve(ToolTypeEnum.API, executor.config.model_dump(mode="json"), extended=True)
    if protocol == ExecutionProtocol.ASYNC:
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
    stage = "request"
    http_status = None
    try:
        body_deadline = time.monotonic() + timeout
        with executor.request_stream(request, timeout=timeout) as response:
            http_status = response.status_code
            stage = "response"
            payload = parse_http_payload(response, deadline=body_deadline)
        if not 200 <= http_status < 300:
            finish_execution(
                execution,
                ToolExecutionStatus.FAILED,
                message=_upstream_error(payload.result, request, executor.config.api_config.auth_config.model_dump()),
                expected=ToolExecutionStatus.SUBMITTING,
            )
            return _async_response(execution, ToolExecutionStatus.SUBMIT_UNKNOWN)
        stage = "receipt"
        snapshot = _poll_snapshot(executor.config, payload.result, request, username)
        encrypted = cipher.encrypt(json.dumps(snapshot, ensure_ascii=False, allow_nan=False))
    except Exception as error:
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


def _retryable_http(http_status, result, rules):
    """只将上游契约明确声明的错误视为任务仍可查询。"""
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


def _finish_poll_failure(execution, message, *, stage="poll_outcome", outcome="failed"):
    if finish_execution(execution, ToolExecutionStatus.FAILED, message=message):
        report_execution_stage(stage, outcome, using=execution._state.db)


def _finish_poll_timeout(execution):
    if finish_execution(execution, ToolExecutionStatus.TIMED_OUT, message=gettext("等待上游任务超时")):
        report_execution_stage("poll_outcome", "timed_out", using=execution._state.db)
        logger.info(
            "API tool poll deadline exceeded",
            extra={"execution_uid": str(execution.uid), "api_tool_stage": "poll", "outcome": "timed_out"},
        )


def _retry_poll(execution, snapshot, stage):
    """暂时不可用时只更新下次到期时间，由下一轮扫描查询同一个任务。"""
    now = timezone.now()
    if now >= execution.deadline_at:
        _finish_poll_timeout(execution)
        return
    if reschedule_poll(execution, now=now, interval=snapshot["interval"], stage=stage):
        if stage != "processing":
            report_execution_stage("poll_outcome", stage, using=execution._state.db)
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
    status_path = resolved_path(rules.status_path)
    upstream_id = str(snapshot["upstream_id"])
    task_keys = {"task_id", "upstream_id"}
    id_key = id_path[-1]
    # 通用主键、数字键和数组索引只在配置的绝对路径匹配。
    if isinstance(id_key, str) and id_key.lower() not in {"id", "uid"} and not id_key.isdecimal():
        task_keys.add(id_key.lower())

    def omit_transport(path, value):
        key = path[-1].lower() if path and isinstance(path[-1], str) else None
        return path == status_path or (
            (path == id_path or key in task_keys) and type(value) in (str, int) and str(value) == upstream_id
        )

    selected = _path_value(payload, rules.result_path) if selected_path else payload
    if selected is _MISSING:
        raise ApiHttpPayloadError(gettext("上游响应缺少配置的结果字段"))
    return _public_result(
        selected,
        request,
        snapshot.get("api_config", {}).get("auth_config", {}),
        path=selected_path,
        omit_transport=omit_transport,
    )


def poll_execution(execution_id):
    """单条执行锁减少重复请求，数据库决定此轮是否到期及可发布。"""
    now = timezone.now()
    execution = dispatched_poll(execution_id, now)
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
    except SoftTimeLimitExceeded:
        raise
    except Exception as error:
        logger.warning(
            "Protected API poll snapshot unavailable",
            extra={
                "execution_uid": str(execution.uid),
                "api_tool_stage": "poll_snapshot",
                "error_type": type(error).__name__,
            },
        )
        _finish_poll_failure(execution, gettext("无法读取本次任务的轮询配置"), stage="snapshot_error")
        return

    pending = PendingAttachments(lambda: execution)
    published = False
    remaining = (execution.deadline_at - timezone.now()).total_seconds()
    if remaining <= 0:
        _finish_poll_timeout(execution)
        return
    try:
        # HTTP 读体预算不能超过本地任务剩余寿命，读完后仍需复核截止时间再发布。
        timeout = min(remaining, settings.API_TOOL_POLL_HTTP_TIMEOUT)
        body_deadline = time.monotonic() + timeout
        with ApiToolExecutor.request_stream(request, timeout=timeout) as response:
            http_status = response.status_code
            payload = parse_http_payload(response, on_file=pending.add, deadline=body_deadline)
        if timezone.now() >= execution.deadline_at:
            _finish_poll_timeout(execution)
            return
        auth_config = snapshot["api_config"]["auth_config"]
        if not 200 <= http_status < 300:
            if _retryable_http(http_status, payload.result, rules):
                _retry_poll(execution, snapshot, "retryable_upstream_error")
            else:
                _finish_poll_failure(
                    execution, _upstream_error(payload.result, request, auth_config, snapshot["upstream_id"])
                )
            return
        value = _path_value(payload.result, rules.status_path)
        upstream_status = str(value) if value is not None and value is not _MISSING else None
        # 明确的上游状态优先。文件可以独立表示完成，混合结果只有缺状态时才沿用文件语义。
        if upstream_status in rules.failure_values or payload.kind is None:
            _finish_poll_failure(
                execution, _upstream_error(payload.result, request, auth_config, snapshot["upstream_id"])
            )
        elif (
            upstream_status in rules.success_values
            or payload.kind == ApiResultKind.FILES
            or (payload.kind == ApiResultKind.MIXED and upstream_status is None)
        ):
            result = (
                _public_poll_result(payload.result, rules, snapshot, request)
                if payload.kind != ApiResultKind.FILES
                else None
            )
            published = finish_execution(
                execution, ToolExecutionStatus.SUCCEEDED, result=result, pending_files=pending, result_kind=payload.kind
            )
        elif upstream_status is None:
            raise ApiHttpPayloadError(gettext("上游 JSON 响应缺少配置的状态字段"))
        else:
            _retry_poll(execution, snapshot, "processing")
    except SoftTimeLimitExceeded:
        _retry_poll(execution, snapshot, "task_soft_timeout")
    except requests.RequestException:
        _retry_poll(execution, snapshot, "transport_interrupted")
    except ApiHttpPayloadError as error:
        if error.retryable:
            _retry_poll(execution, snapshot, "result_interrupted")
        else:
            _finish_poll_failure(execution, str(error), outcome="protocol_error")
    finally:
        if not published:
            # 未完整读取、结果发布失败或其他 Worker 已发布时，只删除本轮上传的对象。
            pending.discard()


def execute_debug_trial(config, params, stage, username):
    """单步试调只采样响应字段和文件元数据，完整调试负责持久化产物。"""
    if stage == ApiDebugStage.SUBMIT:
        # 此时编辑器正在采样提交回包，尚未生成完整的输出及分页配置。
        executor = ApiToolExecutor({**config, "output_config": {"enable_grouping": False}})
        request = executor.prepare_request(params)
        api_config = executor.config.api_config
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
        "result": _public_result(payload.result, request, api_config.auth_config.model_dump()),
        "attachments": payload.attachments,
    }
