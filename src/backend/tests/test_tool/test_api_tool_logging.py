# -*- coding: utf-8 -*-
import json
import logging
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import patch

import pytest
import requests
from bk_resource.exceptions import APIRequestError
from blueapps.utils.logger import logger as application_logger
from django.urls import resolve
from opentelemetry.instrumentation.requests import RequestsInstrumentor
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from rest_framework.test import APIRequestFactory, force_authenticate

from api.bk_base.default import DebugQuerySyncResource
from core.observability import BKResourceAPIInstrumentor
from services.web.bkbase import query as bkbase_query
from services.web.scene.models import Scene
from services.web.tool.executor.tool import ApiToolExecutor
from tests.test_tool.test_api_tool_files import NAMESPACE, USER, UpstreamResponse
from tests.test_tool.test_api_tool_files import file_tool as _file_tool
from tests.test_tool.test_platform_data_sources import NAMESPACE as CANDIDATE_NAMESPACE
from tests.test_tool.test_platform_data_sources import _source

file_tool = _file_tool

SYNTHETIC_TOKEN = "test-only-auth-marker"
HIDDEN_VALUE = "test-only-hidden-marker"
TASK_ID = "test-only-upstream-id"
POLL_LITERAL = "test-only-fixed-poll-parameter"


def _call(method, path, payload=None):
    match = resolve(path)
    request_factory = getattr(APIRequestFactory(), method)
    request = request_factory(path, payload or {}, **({"format": "json"} if method != "get" else {}))
    force_authenticate(request, user=SimpleNamespace(username=USER, is_authenticated=True))
    return match.func(request, **match.kwargs)


@pytest.fixture
def captured_resource_logs(caplog):
    logger = logging.getLogger("bk_resource")
    with caplog.at_level(logging.INFO, logger=logger.name):
        logger.addHandler(caplog.handler)
        try:
            yield caplog
        finally:
            logger.removeHandler(caplog.handler)


@pytest.fixture
def tool_management_permission():
    with (
        patch("apps.permission.handlers.service.PermissionService.is_allowed", return_value=True),
        patch("apps.permission.handlers.service.PermissionService.has_action_any_permission", return_value=True),
    ):
        yield


def _polling():
    return {
        "task_id_path": "id",
        "timeout_minutes": 60,
        "poll_request": {
            "url": "https://files.example.invalid/status/{task_id}",
            "method": "GET",
            "parameters": [
                {"name": "task_id", "position": "path", "source": "task_id"},
                {"name": "key", "position": "query", "source": "literal", "value": POLL_LITERAL},
            ],
        },
        "poll_response": {"status_path": "status", "success_values": ["done"]},
    }


def _private_config(tool):
    config = deepcopy(tool.config)
    config["api_config"]["headers"] = [{"key": "Authorization", "value": SYNTHETIC_TOKEN}]
    config["input_variable"][0].update({"is_show": False, "default_value": HIDDEN_VALUE})
    return config


@pytest.mark.django_db
@pytest.mark.parametrize("stage", ["submit", "poll", "full"])
def test_debug_route_does_not_log_headers_hidden_values_or_upstream_result(
    file_tool, tool_management_permission, captured_resource_logs, stage
):
    tool, _ = file_tool
    config = _private_config(tool)
    params = {"debug_stage": stage, "tool_variables": [{"raw_name": "condition", "value": HIDDEN_VALUE}]}
    if stage == "poll":
        config["output_config"]["polling"] = _polling()
        params["poll_params"] = [
            {"position": "path", "name": "task_id", "value": TASK_ID},
            {"position": "query", "name": "key", "value": POLL_LITERAL},
        ]
    upstream = UpstreamResponse("application/json", json.dumps({"id": TASK_ID}).encode())
    with patch("services.web.tool.executor.tool.requests.request", return_value=upstream) as request:
        response = _call(
            "post",
            f"/api/v1/namespaces/{NAMESPACE}/tool/tool_execute_debug/",
            {"tool_type": "api", "config": config, "params": params},
        )

    assert response.status_code == 200, response.data
    assert response.data["data"]["result"] == {"id": TASK_ID}
    assert request.call_args.kwargs["headers"]["Authorization"] == SYNTHETIC_TOKEN
    assert all(
        marker not in captured_resource_logs.text for marker in (SYNTHETIC_TOKEN, HIDDEN_VALUE, TASK_ID, POLL_LITERAL)
    )


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("mode", "stage", "error_type", "upstream_status"),
    [
        ("sync", "request", "ReadTimeout", "-"),
        ("sync", "response", "ApiHttpPayloadError", "200"),
        ("async", "request", "ReadTimeout", "-"),
        ("async", "response", "ApiHttpPayloadError", "200"),
        ("async", "receipt", "ValueError", "200"),
    ],
)
def test_full_debug_failure_is_diagnosable_from_safe_log_message(
    file_tool, tool_management_permission, caplog, mode, stage, error_type, upstream_status
):
    tool, _ = file_tool
    config = _private_config(tool)
    if mode == "async":
        config["output_config"].update({"response_mode": mode, "polling": _polling()})
    upstream = UpstreamResponse(
        "application/json", json.dumps({"value": TASK_ID}).encode(), fail_after=0 if stage == "response" else None
    )
    request_error = requests.exceptions.ReadTimeout(SYNTHETIC_TOKEN) if stage == "request" else None
    application_logger.addHandler(caplog.handler)
    try:
        with patch(
            "services.web.tool.executor.tool.requests.request", return_value=upstream, side_effect=request_error
        ):
            response = _call(
                "post",
                f"/api/v1/namespaces/{NAMESPACE}/tool/tool_execute_debug/",
                {
                    "tool_type": "api",
                    "config": config,
                    "params": {
                        "debug_stage": "full",
                        "tool_variables": [{"raw_name": "condition", "value": HIDDEN_VALUE}],
                    },
                },
            )
    finally:
        application_logger.removeHandler(caplog.handler)

    assert response.status_code == 200, response.data
    result = response.data["data"]
    execution_id = result["execution_id"]
    if mode == "sync":
        assert result["status_code"] == (500 if upstream_status == "-" else int(upstream_status))
        assert result["result"] is None
        assert result["attachments"] == []
    else:
        assert result["status"] == "submit_unknown"
    assert any(
        all(
            part in record.getMessage()
            for part in (
                f"execution_uid={execution_id}",
                f"stage={stage}",
                f"error_type={error_type}",
                f"upstream_http_status={upstream_status}",
            )
        )
        for record in caplog.records
    )
    assert all(marker not in caplog.text for marker in (SYNTHETIC_TOKEN, HIDDEN_VALUE, TASK_ID))


@pytest.mark.django_db
def test_square_route_does_not_log_execution_data(file_tool, tool_management_permission, captured_resource_logs):
    tool, scene = file_tool
    tool.config = _private_config(tool)
    tool.save(update_fields=["config"])
    upstream = UpstreamResponse("application/json", json.dumps({"id": TASK_ID}).encode())
    with patch("services.web.tool.executor.tool.requests.request", return_value=upstream) as request:
        response = _call(
            "post",
            f"/api/v1/namespaces/{NAMESPACE}/tool/{tool.uid}/execute/",
            {
                "scope_type": "scene",
                "scope_id": str(scene.scene_id),
                "record_history": False,
                "params": {"tool_variables": [{"raw_name": "condition", "value": HIDDEN_VALUE}]},
            },
        )

    assert response.status_code == 200, response.data
    assert response.data["data"]["result"] == {"id": TASK_ID}
    assert request.call_args.kwargs["json"] == {"filter": HIDDEN_VALUE}
    assert HIDDEN_VALUE not in captured_resource_logs.text
    assert TASK_ID not in captured_resource_logs.text


@pytest.mark.django_db
@pytest.mark.parametrize("management_scope", ["platform", "scene"])
@pytest.mark.parametrize("operation", ["create", "update", "detail"])
def test_manage_tool_routes_do_not_log_polling_literal(
    file_tool, tool_management_permission, captured_resource_logs, management_scope, operation
):
    tool, scene = file_tool
    config = _private_config(tool)
    config["output_config"].update({"response_mode": "async", "polling": _polling()})
    base = f"/api/v1/namespaces/{NAMESPACE}/tool"
    path = f"{base}/{management_scope}/"
    payload = {"name": f"Log fixture {management_scope}", "tool_type": "api", "config": config, "tags": []}
    if management_scope == "scene":
        payload["scene_id"] = str(scene.scene_id)
    created = _call("post", path, payload)
    assert created.status_code == 200, created.data
    uid = created.data["uid"]
    if operation != "create":
        captured_resource_logs.clear()
        if operation == "update":
            update_payload = {"config": config, "tags": []}
            if management_scope == "scene":
                update_payload["scene_id"] = str(scene.scene_id)
            updated = _call("put", f"{path}{uid}/", update_payload)
            assert updated.status_code == 200, updated.data
        else:
            detail = _call("get", f"{base}/{uid}/")
            assert detail.status_code == 200, detail.data
            parameters = detail.data["config"]["output_config"]["polling"]["poll_request"]["parameters"]
            assert parameters[1]["value"] == POLL_LITERAL

    assert POLL_LITERAL not in captured_resource_logs.text


@pytest.mark.django_db
@pytest.mark.parametrize("failed", [False, True])
def test_bkbase_candidate_query_preserves_sdk_diagnostics_without_request_capture(
    tool_management_permission, captured_resource_logs, failed
):
    scene = Scene.objects.create(name="Logging candidate scope")
    source, _ = _source(
        "Candidate with private values",
        scene,
        sql_template="SELECT {{ bind('identity') }} AS value, 'label' AS label",
        schema=[
            {
                "name": "identity",
                "value_type": "string",
                "required": True,
                "source": {"kind": "builtin", "field_category": "input"},
            }
        ],
    )
    sql_marker, row_marker = "test-only-candidate-input", "test-only-account-row"
    diagnostic = "Candidate SDK diagnostic"
    upstream = requests.Response()
    upstream.status_code = 200
    upstream.request = requests.Request("POST", "https://bkbase.example.invalid/query_sync/").prepare()
    upstream._content = json.dumps(
        {"result": False, "code": 42, "message": f"{diagnostic} token={SYNTHETIC_TOKEN}"}
        if failed
        else {"result": True, "data": {"list": [{"value": "590", "label": row_marker}]}}
    ).encode()
    ordinary_message = "Ordinary SDK diagnostic"
    ordinary_response = requests.Response()
    ordinary_response.status_code = 200
    ordinary_response.request = upstream.request
    ordinary_response._content = json.dumps({"result": False, "code": 42, "message": ordinary_message}).encode()
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    tracer = provider.get_tracer("test-candidate-logs")
    instrumentor = BKResourceAPIInstrumentor()
    instrumentor.instrument()
    try:
        with (
            patch("tool.resources.data_sources.get_request_username", return_value=USER),
            patch.object(DebugQuerySyncResource, "base_url", "https://bkbase-debug.example.invalid"),
            patch("requests.Session.request", side_effect=[upstream, ordinary_response]) as query,
            patch("core.observability.trace.get_tracer", return_value=tracer),
        ):
            response = _call(
                "post",
                f"/api/v1/namespaces/{CANDIDATE_NAMESPACE}/tool/data_sources/query/",
                {
                    "data_source_uid": str(source.uid),
                    "scope_type": "scene",
                    "scope_id": str(scene.scene_id),
                    "params": {"identity": sql_marker},
                },
            )
            assert not any(span.name.endswith("QuerySyncResource") for span in exporter.get_finished_spans())
            with pytest.raises(APIRequestError):
                bkbase_query.query_sync("SELECT 1")
    finally:
        instrumentor.uninstrument()
        provider.shutdown()

    candidate_request = query.call_args_list[0].kwargs
    assert candidate_request["url"].startswith("https://bkbase-debug.example.invalid/")
    assert sql_marker in candidate_request["json"]["sql"]
    if failed:
        assert response.status_code == 400, response.data
        assert diagnostic not in response.data["message"]
        assert any(
            diagnostic in record.getMessage() and getattr(record, "url", None) == upstream.request.url
            for record in captured_resource_logs.records
        )
        assert SYNTHETIC_TOKEN not in captured_resource_logs.text
    else:
        assert response.status_code == 200, response.data
        assert response.data["items"] == [{"value": "590", "label": row_marker}]
    assert sql_marker not in captured_resource_logs.text
    assert row_marker not in captured_resource_logs.text
    assert ordinary_message in captured_resource_logs.text
    spans = exporter.get_finished_spans()
    assert sum(span.name.endswith(".QuerySyncResource") for span in spans) == 1
    for span in spans:
        assert sql_marker not in span.to_json()
        assert row_marker not in span.to_json()


def test_sensitive_upstream_http_url_is_not_added_to_automatic_trace():
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    instrumentor = RequestsInstrumentor()
    instrumentor.instrument(tracer_provider=provider)

    def fake_send(adapter, request, **kwargs):
        response = requests.Response()
        response.status_code = 200
        response.url = request.url
        response._content = b"{}"
        response._content_consumed = True
        return response

    upstream = {
        "method": "GET",
        "url": f"https://files.example.invalid/status/{TASK_ID}",
        "params": {"key": POLL_LITERAL},
    }
    try:
        with patch.object(requests.adapters.HTTPAdapter, "send", autospec=True, side_effect=fake_send):
            with ApiToolExecutor.request_stream(upstream) as response:
                assert response.status_code == 200
                assert TASK_ID in response.url and POLL_LITERAL in response.url
            requests.get("https://files.example.invalid/unrelated", timeout=1)
    finally:
        instrumentor.uninstrument()
        provider.shutdown()

    spans = exporter.get_finished_spans()
    assert len(spans) == 1
    assert "unrelated" in (spans[0].attributes.get("http.url") or spans[0].attributes.get("url.full"))
