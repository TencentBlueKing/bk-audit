# -*- coding: utf-8 -*-
import json
from datetime import timedelta
from unittest.mock import patch

import pytest
import requests
from django.utils import timezone

from services.web.tool.async_execution import _public_poll_result
from services.web.tool.constants import ApiPollResponse
from services.web.tool.models import ToolExecution
from tests.test_tool.test_api_tool_files import UpstreamResponse, _run
from tests.test_tool.test_api_tool_files import file_tool as _file_tool

file_tool = _file_tool


@pytest.mark.parametrize("result_path", [None, "data.report"])
def test_poll_result_removes_matched_transport_fields_at_every_depth(result_path):
    rules = ApiPollResponse(status_path="data.status", success_values=["SUCCESS"], result_path=result_path)
    snapshot = {
        "task_id_path": "data.id",
        "upstream_id": 42,
        "api_config": {"auth_config": {"config": {"bk_app_secret": "configured-secret"}}},
    }
    request = {
        "headers": {
            "Authorization": "Bearer credential",
            "X-Example-Auth": "private-auth",
            "X-Client-Certificate": "opaque-value",
            "X-Report-Type": "request-format",
        },
        "params": {"access_token": "secret-value"},
    }
    report = {
        "task_id": 42,
        "X-Example-Auth": "private-auth",
        "X-Report-Type": "report",
        "count": 42,
        "children": [
            {
                "upstream_id": "42",
                "count": 42,
                "access_token": "secret-value",
                "id": 42,
                "X-Client-Certificate": "opaque-value",
            },
            {
                "task_id": 43,
                "X-Client-Certificate": "report-value",
                "password": "other-private",
                "Authorization": "new-authorization",
                "access_token": "new-token",
            },
        ],
        "echo": ["Bearer credential", "secret-value", "configured-secret", "report"],
    }
    payload = {"data": {"status": "SUCCESS", "id": 42, "report": report}}
    expected_report = {
        "X-Report-Type": "report",
        "count": 42,
        "children": [
            {"count": 42, "id": 42},
            {
                "task_id": 43,
                "X-Client-Certificate": "report-value",
                "password": "***",
                "Authorization": "***",
                "access_token": "***",
            },
        ],
        "echo": ["***", "***", "***", "report"],
    }
    expected = expected_report if result_path else {"data": {"report": expected_report}}

    assert _public_poll_result(payload, rules, snapshot, request) == expected
    assert report["task_id"] == 42


def test_result_path_can_select_transport_identifier_without_exposing_its_value():
    rules = ApiPollResponse(status_path="data.status", success_values=["SUCCESS"], result_path="data.id")
    payload = {"data": {"status": "SUCCESS", "id": 42}}

    assert _public_poll_result(payload, rules, {"task_id_path": "data.id", "upstream_id": 42}, {}) is None


@pytest.mark.parametrize(
    ("identifier_index", "selected_path"), [("0", "data"), ("00", "data.items"), ("0", "data.items.00")]
)
def test_poll_result_hides_array_identifier_by_index_without_shifting_business_items(identifier_index, selected_path):
    rules = ApiPollResponse(status_path="data.status", success_values=["SUCCESS"], result_path=selected_path)
    snapshot = {"task_id_path": f"data.items.{identifier_index}", "upstream_id": 42}
    payload = {"data": {"items": [42, 42, {"0": 42, "00": 42}]}}
    expected_items = [None, 42, {"0": 42, "00": 42}]
    expected = {"data": {"items": expected_items}}
    for key in selected_path.split("."):
        expected = expected[int(key)] if isinstance(expected, list) else expected[key]

    assert _public_poll_result(payload, rules, snapshot, {}) == expected
    assert payload["data"]["items"][0] == 42


def test_result_path_hides_custom_identifier_echoes_and_sensitive_roots():
    rules = ApiPollResponse(status_path="data.status", success_values=["SUCCESS"], result_path="data.report")
    snapshot = {"task_id_path": "data.job_id", "upstream_id": 42}
    payload = {"data": {"report": [{"job_id": "42", "count": 42}, {"job_id": 43}], "password": "password-value"}}

    assert _public_poll_result(payload, rules, snapshot, {}) == [{"count": 42}, {"job_id": 43}]
    rules.result_path = "data.password"
    assert _public_poll_result(payload, rules, snapshot, {}) == "***"


@pytest.mark.parametrize("result_path", [None, "data.token_summary"])
def test_poll_result_preserves_business_fields_and_deep_values(result_path):
    rules = ApiPollResponse(status_path="data.status", success_values=["SUCCESS"], result_path=result_path)
    snapshot = {"task_id_path": "data.id", "upstream_id": "opaque-task-id"}
    request = {"params": {"token_count": 7, "authorization_status": "allowed"}}
    report = {"token_count": 7, "authorization_status": "allowed", "value": "report"}
    for _ in range(12):
        report = {"details": [report]}
    payload = {"data": {"id": "opaque-task-id", "status": "SUCCESS", "token_summary": report}}

    expected = report if result_path else {"data": {"token_summary": report}}
    assert _public_poll_result(payload, rules, snapshot, request) == expected


def test_poll_result_masks_known_credentials_and_secret_text_without_matching_business_key_fragments():
    rules = ApiPollResponse(status_path="data.status", success_values=["SUCCESS"], result_path="data.report")
    snapshot = {"task_id_path": "data.id", "upstream_id": "opaque-task-id"}
    registered = "fixture-registered-secret-value"
    pem = "-----BEGIN PRIVATE KEY-----\nsynthetic-key\n-----END PRIVATE KEY-----"
    report = {
        "api_secret": "opaque-api-secret",
        "client_secret": "unused-client-secret",
        "id_token": "opaque-id-token",
        "passwd": "opaque-passwd",
        "refresh_token": "rotated-refresh-token",
        "private_key": "opaque-private-key",
        "client_secret_rotated": True,
        "refresh_token_count": 4,
        "private_key_status": "configured",
        "note": f"before {registered} between {pem} after",
    }

    with patch("core.sensitive._sensitive_values", {registered}):
        result = _public_poll_result({"data": {"report": report}}, rules, snapshot, {})

    assert result == {
        "api_secret": "***",
        "client_secret": "***",
        "id_token": "***",
        "passwd": "***",
        "refresh_token": "***",
        "private_key": "***",
        "client_secret_rotated": True,
        "refresh_token_count": 4,
        "private_key_status": "configured",
        "note": "before *** between *** after",
    }


@pytest.fixture
def async_tool(file_tool):
    tool, scene = file_tool
    config = tool.config
    config["api_config"]["headers"] = [{"key": "X-Example-Auth", "value": "fixture-original"}]
    config["output_config"].update(
        {
            "response_mode": "async",
            "polling": {
                "task_id_path": "data.id",
                "timeout_minutes": 5,
                "poll_request": {
                    "method": "GET",
                    "url": "https://files.example.invalid/status/{upstream_id}",
                    "parameters": [{"name": "upstream_id", "position": "path", "source": "task_id"}],
                },
                "poll_response": {
                    "status_path": "data.status",
                    "success_values": ["SUCCESS"],
                    "failure_values": ["FAILED"],
                    "result_path": "data.payload",
                    "retryable_errors": [
                        {"http_status": 500, "error_code": "INTERNAL", "detail_code": "RESULT_UNAVAILABLE"}
                    ],
                },
            },
        }
    )
    tool.save(update_fields=["config"])
    return tool, scene


def _response(status, payload):
    response = UpstreamResponse("application/json", json.dumps(payload).encode())
    response.status_code = status
    return response


def _due(execution):
    ToolExecution.objects.filter(pk=execution.pk).update(next_poll_at=timezone.now() - timedelta(seconds=1))


@pytest.mark.django_db
def test_ambiguous_submission_is_never_resubmitted(async_tool):
    tool, scene = async_tool
    with patch("services.web.tool.executor.tool.requests.request", side_effect=requests.ReadTimeout) as upstream:
        result = _run(tool, scene, True)
        from services.web.tool.tasks import (
            poll_api_tool_execution,
            scan_api_tool_executions,
        )

        with patch.object(poll_api_tool_execution, "apply_async") as dispatch:
            scan_api_tool_executions.run()

    assert result["data"]["response_mode"] == "async"
    assert result["data"]["status"] == "submit_unknown"
    record = ToolExecution.objects.get(uid=result["data"]["execution_id"])
    assert record.finished_at is not None and record.next_poll_at is None
    upstream.assert_called_once()
    assert upstream.call_args.kwargs["method"] == "post"
    dispatch.assert_not_called()


@pytest.mark.django_db
def test_worker_uses_old_snapshot_and_polls_last_success_only_once(async_tool):
    tool, scene = async_tool
    with patch(
        "services.web.tool.executor.tool.requests.request",
        return_value=_response(202, {"data": {"id": "old-upstream-id"}}),
    ):
        result = _run(tool, scene, True)
    record = ToolExecution.objects.get(uid=result["data"]["execution_id"])
    assert record.status == "processing"
    assert "old-upstream-id" not in json.dumps(record.context_data)
    assert "fixture-original" not in json.dumps(record.context_data)

    tool.config["api_config"]["headers"][0]["value"] = "fixture-updated"
    tool.save(update_fields=["config"])
    _due(record)
    from services.web.tool.tasks import poll_api_tool_execution

    with patch(
        "services.web.tool.executor.tool.requests.request",
        return_value=_response(200, {"data": {"status": "SUCCESS", "payload": {"count": 3}}}),
    ) as upstream:
        poll_api_tool_execution.run(record.pk)
        poll_api_tool_execution.run(record.pk)

    record.refresh_from_db()
    assert record.status == "succeeded"
    assert record.output_data == {"count": 3}
    assert record.finished_at is not None and record.next_poll_at is None
    upstream.assert_called_once()
    assert upstream.call_args.kwargs["url"] == "https://files.example.invalid/status/old-upstream-id"
    assert upstream.call_args.kwargs["headers"] == {"X-Example-Auth": "fixture-original"}
    assert upstream.call_args.kwargs["allow_redirects"] is False


@pytest.mark.django_db
def test_result_unavailable_retries_original_id_before_the_original_deadline(async_tool):
    tool, scene = async_tool
    with patch(
        "services.web.tool.executor.tool.requests.request",
        return_value=_response(202, {"data": {"id": "retry-this-id"}}),
    ):
        record = ToolExecution.objects.get(uid=_run(tool, scene, True)["data"]["execution_id"])
    _due(record)
    from services.web.tool.tasks import poll_api_tool_execution

    unavailable = _response(500, {"error": {"code": "INTERNAL", "details": [{"code": "RESULT_UNAVAILABLE"}]}})
    with patch("services.web.tool.executor.tool.requests.request", return_value=unavailable):
        poll_api_tool_execution.run(record.pk)

    deadline = record.deadline_at
    record.refresh_from_db()
    assert record.status == "processing"
    assert timezone.now() < record.next_poll_at <= record.deadline_at == deadline

    ToolExecution.objects.filter(pk=record.pk).update(deadline_at=timezone.now() - timedelta(seconds=1))
    _due(record)
    with patch("services.web.tool.executor.tool.requests.request") as upstream:
        poll_api_tool_execution.run(record.pk)
    record.refresh_from_db()
    assert record.status == "timed_out"
    upstream.assert_not_called()


@pytest.mark.django_db
def test_missing_poll_status_cannot_match_literal_none(async_tool):
    tool, scene = async_tool
    tool.config["output_config"]["polling"]["poll_response"]["success_values"] = ["None"]
    tool.save(update_fields=["config"])
    with patch("services.web.tool.executor.tool.requests.request", return_value=_response(202, {"data": {"id": "up"}})):
        record = ToolExecution.objects.get(uid=_run(tool, scene, True)["data"]["execution_id"])
    _due(record)
    from services.web.tool.tasks import poll_api_tool_execution

    with patch(
        "services.web.tool.executor.tool.requests.request", return_value=_response(200, {"data": {"sample": 1}})
    ):
        poll_api_tool_execution.run(record.pk)
    record.refresh_from_db()
    assert record.status == "processing"
    assert record.output_data is None


@pytest.mark.django_db
def test_default_poll_result_hides_transport_metadata_without_removing_business_fields(async_tool):
    tool, scene = async_tool
    tool.config["output_config"]["polling"]["poll_response"].pop("result_path")
    tool.save(update_fields=["config"])
    with patch(
        "services.web.tool.executor.tool.requests.request",
        return_value=_response(202, {"data": {"id": "upstream-identifier"}}),
    ):
        record = ToolExecution.objects.get(uid=_run(tool, scene, True)["data"]["execution_id"])
    _due(record)
    from services.web.tool.tasks import poll_api_tool_execution

    report = {"task_id": "business-id", "status": "complete", "id": "report-id", "count": 4}
    payload = {
        "task_id": "upstream-identifier",
        "X-Example-Auth": "fixture-original",
        "data": {"id": "upstream-identifier", "status": "SUCCESS", "report": report},
    }
    with patch("services.web.tool.executor.tool.requests.request", return_value=_response(200, payload)):
        poll_api_tool_execution.run(record.pk)

    record.refresh_from_db()
    assert record.status == "succeeded"
    assert record.output_data == {"data": {"report": report}}


@pytest.mark.special
@pytest.mark.django_db(transaction=True, available_apps=["services.web.scene", "services.web.tool"])
def test_real_worker_reads_web_snapshot_from_default_queue(async_tool):
    import threading
    import time
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    from django.conf import settings

    from services.web.tool.tasks import scan_api_tool_executions
    from tests.test_ai_assistant.special.process_worker import (
        running_worker_process,
        using_test_broker,
    )

    calls = []

    class FixtureGateway(BaseHTTPRequestHandler):
        def _write_json(self, status, data):
            body = json.dumps(data).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            self.rfile.read(int(self.headers.get("Content-Length", "0")))
            calls.append(("POST", self.path, self.headers.get("X-Example-Auth")))
            self._write_json(202, {"data": {"id": "worker-id"}})

        def do_GET(self):
            calls.append(("GET", self.path, self.headers.get("X-Example-Auth")))
            self._write_json(200, {"data": {"status": "SUCCESS", "payload": {"count": 7}}})

        def log_message(self, *args):
            pass

    tool, scene = async_tool
    with ThreadingHTTPServer(("127.0.0.1", 0), FixtureGateway) as server:
        gateway = threading.Thread(target=server.serve_forever, daemon=True)
        gateway.start()
        try:
            origin = f"http://127.0.0.1:{server.server_port}"
            tool.config["api_config"]["url"] = origin + "/report"
            tool.config["output_config"]["polling"]["poll_request"]["url"] = origin + "/status/{upstream_id}"
            tool.save(update_fields=["config"])
            record = ToolExecution.objects.get(uid=_run(tool, scene, True)["data"]["execution_id"])
            _due(record)
            queue = settings.CELERY_TEST_QUEUE_PREFIX + ":api-tool-poll"
            with (
                using_test_broker(queue_name=queue),
                running_worker_process(
                    queue_name=queue,
                    include_modules=("services.web.tool.tasks",),
                    enable_special_handlers=False,
                    pool="gevent",
                    log_scene="api-tool-poll",
                ),
            ):
                scan_api_tool_executions.run()
                deadline = time.monotonic() + settings.CELERY_TEST_TASK_TIMEOUT
                while time.monotonic() < deadline:
                    record.refresh_from_db()
                    if record.finished_at is not None:
                        break
                    time.sleep(0.05)
            assert record.status == "succeeded"
            assert record.output_data == {"count": 7}
            assert calls == [
                ("POST", "/report", "fixture-original"),
                ("GET", "/status/worker-id", "fixture-original"),
            ]
        finally:
            server.shutdown()
            gateway.join(timeout=2)
