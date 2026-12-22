# -*- coding: utf-8 -*-
import json
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
import requests
from billiard.exceptions import SoftTimeLimitExceeded
from django.core.cache import cache
from django.core.cache.backends import base, locmem
from django.utils import timezone

from services.web.tool.async_execution import (
    _public_poll_result,
    _upstream_error,
    poll_execution,
)
from services.web.tool.constants import ApiPollResponse
from services.web.tool.models import ToolExecution
from tests.test_tool.test_api_tool_files import BOUNDARY, MIXED, UpstreamResponse, _run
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
        "X-Report-Type": "request-format",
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
        "X-Report-Type": "request-format",
        "count": 42,
        "children": [
            {"count": 42, "id": 42},
            {
                "task_id": 43,
                "X-Client-Certificate": "report-value",
                "password": "other-private",
                "Authorization": "new-authorization",
                "access_token": "new-token",
            },
        ],
        "echo": ["***", "***", "***", "report"],
    }
    expected = expected_report if result_path else {"data": {"report": expected_report}}

    assert _public_poll_result(payload, rules, snapshot, request) == expected
    assert report["task_id"] == 42


def test_upstream_error_preserves_normal_text_and_masks_credentials():
    request = {
        "headers": {
            "Authorization": "Bearer fixture-auth-token",
            "X-Version": "1",
            "Content-Type": "application/json",
        },
    }
    result = {
        "error": {
            "message": "status 1 invalid application/json (fixture-app-secret / fixture-auth-token)",
        },
    }

    assert _upstream_error(result, request, {"config": {"bk_app_secret": "fixture-app-secret"}}, "1") == (
        "status 1 invalid application/json (*** / ***)"
    )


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


def test_result_path_hides_custom_identifier_echoes_and_preserves_business_roots():
    rules = ApiPollResponse(status_path="data.status", success_values=["SUCCESS"], result_path="data.report")
    snapshot = {"task_id_path": "data.job_id", "upstream_id": 42}
    payload = {"data": {"report": [{"job_id": "42", "count": 42}, {"job_id": 43}], "password": "password-value"}}

    assert _public_poll_result(payload, rules, snapshot, {}) == [{"count": 42}, {"job_id": 43}]
    rules.result_path = "data.password"
    assert _public_poll_result(payload, rules, snapshot, {}) == "password-value"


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
        "api_secret": "opaque-api-secret",
        "client_secret": "unused-client-secret",
        "id_token": "opaque-id-token",
        "passwd": "opaque-passwd",
        "refresh_token": "rotated-refresh-token",
        "private_key": "opaque-private-key",
        "client_secret_rotated": True,
        "refresh_token_count": 4,
        "private_key_status": "configured",
        "note": "before *** between *** after",
    }


@pytest.fixture
def async_tool(file_tool, monkeypatch, request):
    scan_key = f"celery:test:scan_api_tool_executions:{request.node.name}"
    monkeypatch.setattr("services.web.tool.tasks._POLL_SCAN_CACHE_KEY", scan_key)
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
                },
            },
        }
    )
    tool.save(update_fields=["config"])
    try:
        yield tool, scene
    finally:
        cache.delete(scan_key)


def _response(status, payload):
    response = UpstreamResponse("application/json", json.dumps(payload).encode())
    response.status_code = status
    return response


def _due(execution):
    ToolExecution.objects.filter(pk=execution.pk).update(next_poll_at=timezone.now() - timedelta(seconds=1))


@pytest.mark.django_db
def test_abandoned_scan_lease_expires_and_redispatches_unconsumed_poll(async_tool, settings, monkeypatch):
    from services.web.tool.tasks import (
        poll_api_tool_execution,
        scan_api_tool_executions,
    )

    settings.CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
    now = timezone.now()
    clock = SimpleNamespace(time=Mock(return_value=1000))
    scan_clock = Mock(return_value=now)
    monkeypatch.setattr(base, "time", clock)
    monkeypatch.setattr(locmem, "time", clock)
    monkeypatch.setattr("services.web.tool.tasks.timezone.now", scan_clock)
    tool, scene = async_tool
    with patch(
        "services.web.tool.executor.tool.requests.request", return_value=_response(202, {"data": {"id": "lost-poll"}})
    ):
        record = ToolExecution.objects.get(uid=_run(tool, scene, True)["data"]["execution_id"])
    _due(record)
    record.refresh_from_db()
    original_due = record.next_poll_at

    with (
        patch.object(poll_api_tool_execution, "apply_async", side_effect=SystemExit) as interrupted,
        pytest.raises(SystemExit),
    ):
        # 模拟扫描进程在派发时被终止，来不及执行 finally 解锁。
        scan_api_tool_executions.run()
    interrupted.assert_called_once_with(args=(record.pk,))
    record.refresh_from_db()
    lease_end = record.next_poll_at
    assert lease_end > original_due

    with (
        patch.object(
            poll_api_tool_execution, "apply_async", side_effect=lambda args: poll_api_tool_execution.run(*args)
        ) as dispatch,
        patch(
            "services.web.tool.executor.tool.requests.request",
            return_value=_response(200, {"data": {"status": "SUCCESS", "payload": {"count": 7}}}),
        ) as upstream,
    ):
        clock.time.return_value += (lease_end - now).total_seconds() - 1
        scan_clock.return_value = lease_end - timedelta(seconds=1)
        scan_api_tool_executions.run()
        dispatch.assert_not_called()
        record.refresh_from_db()
        assert record.status == "processing" and record.next_poll_at == lease_end

        clock.time.return_value += settings.API_TOOL_POLL_SCAN_INTERVAL
        scan_clock.return_value = lease_end
        scan_api_tool_executions.run()
        poll_api_tool_execution.run(record.pk)

    dispatch.assert_called_once_with(args=(record.pk,))
    upstream.assert_called_once()
    assert upstream.call_args.kwargs["url"] == "https://files.example.invalid/status/lost-poll"
    record.refresh_from_db()
    assert record.status == "succeeded" and record.output_data == {"count": 7} and record.next_poll_at is None


@pytest.mark.django_db
def test_overlapping_polls_publish_only_one_attachment_group(async_tool):
    from services.web.tool.async_execution import poll_execution
    from services.web.tool.tasks import poll_api_tool_execution

    tool, scene = async_tool
    with patch(
        "services.web.tool.executor.tool.requests.request", return_value=_response(202, {"data": {"id": "same-id"}})
    ) as submit:
        record = ToolExecution.objects.get(uid=_run(tool, scene, True)["data"]["execution_id"])
    _due(record)
    submit.assert_called_once()
    stored = {}

    def write(key, file, *, storage):
        stored[key] = file.read()
        if stored[key] == b"older attempt":
            # 让先进入的轮询停在上传之后，模拟租约到期后另一 Worker 已通过锁检查。
            poll_execution(record.pk)

    with (
        patch(
            "services.web.tool.executor.tool.requests.request",
            side_effect=[
                UpstreamResponse("application/pdf", b"older attempt", disposition='attachment; filename="old.pdf"'),
                UpstreamResponse("application/pdf", b"published", disposition='attachment; filename="final.pdf"'),
            ],
        ) as upstream,
        patch("services.web.tool.attachments.write_attachment", side_effect=write),
        patch("services.web.tool.attachments.delete_attachment", side_effect=stored.pop),
    ):
        poll_api_tool_execution.run(record.pk)
        poll_api_tool_execution.run(record.pk)

    record.refresh_from_db()
    assert (record.status, record.next_poll_at, record.context_data["result_kind"]) == ("succeeded", None, "files")
    attachment = record.attachments.get()
    assert attachment.filename == "final.pdf"
    assert stored == {attachment.storage_key: b"published"}
    assert [(call.kwargs["method"], call.kwargs["url"]) for call in upstream.call_args_list] == [
        ("get", "https://files.example.invalid/status/same-id"),
        ("get", "https://files.example.invalid/status/same-id"),
    ]


@pytest.mark.django_db
def test_soft_limit_during_upload_cleans_unpublished_objects_and_keeps_original_id(async_tool):
    from services.web.tool.tasks import poll_api_tool_execution

    tool, scene = async_tool
    stored = {}

    def write(key, file, *, storage):
        stored[key] = file.read()
        if len(stored) == 2:
            raise SoftTimeLimitExceeded()

    with (
        patch(
            "services.web.tool.executor.tool.requests.request",
            side_effect=[
                _response(202, {"data": {"id": "original-id"}}),
                UpstreamResponse(f"multipart/mixed; boundary={BOUNDARY.decode()}", MIXED),
                _response(200, {"data": {"status": "SUCCESS", "payload": {"count": 7}}}),
            ],
        ) as upstream,
        patch("services.web.tool.attachments.write_attachment", side_effect=write),
        patch("services.web.tool.attachments.delete_attachment", side_effect=stored.pop),
    ):
        record = ToolExecution.objects.get(uid=_run(tool, scene, True)["data"]["execution_id"])
        _due(record)
        poll_api_tool_execution.run(record.pk)
        record.refresh_from_db()
        assert record.status == "processing" and record.context_data["poll"]["outcome"] == "task_soft_timeout"
        assert not stored and not record.attachments.exists()
        _due(record)
        poll_api_tool_execution.run(record.pk)

    record.refresh_from_db()
    assert record.status == "succeeded" and record.output_data == {"count": 7}
    assert [call.kwargs["method"] for call in upstream.call_args_list] == ["post", "get", "get"]
    assert {call.kwargs["url"] for call in upstream.call_args_list[1:]} == {
        "https://files.example.invalid/status/original-id"
    }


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
    assert result["data"]["message"] == "没有取得可用于轮询的受理回执"
    record = ToolExecution.objects.get(uid=result["data"]["execution_id"])
    assert record.finished_at is not None and record.next_poll_at is None
    upstream.assert_called_once()
    assert record.context_data["submit"]["error_type"] == "ReadTimeout"
    assert record.context_data["submit"]["http_status"] is None
    assert upstream.call_args.kwargs["method"] == "post"
    dispatch.assert_not_called()


@pytest.mark.django_db
def test_scan_converges_abandoned_submission_without_polling_or_resubmitting(async_tool):
    from services.web.tool.tasks import (
        poll_api_tool_execution,
        scan_api_tool_executions,
    )

    tool, scene = async_tool
    with patch("services.web.tool.executor.tool.requests.request", side_effect=SystemExit) as upstream:
        with pytest.raises(SystemExit):
            _run(tool, scene, True)
        record = ToolExecution.objects.get(tool_uid=tool.uid)
        assert record.status == "submitting"
        _due(record)

        with patch.object(poll_api_tool_execution, "apply_async") as dispatch:
            scan_api_tool_executions.run()
            scan_api_tool_executions.run()

    record.refresh_from_db()
    assert record.status == "submit_unknown" and record.finished_at is not None and record.next_poll_at is None
    upstream.assert_called_once()
    dispatch.assert_not_called()


@pytest.mark.django_db
def test_late_successful_receipt_cannot_restart_an_abandoned_submission(async_tool):
    from services.web.tool.tasks import (
        poll_api_tool_execution,
        scan_api_tool_executions,
    )

    tool, scene = async_tool

    def receive_after_timeout(**kwargs):
        submitting = ToolExecution.objects.get(tool_uid=tool.uid)
        _due(submitting)
        scan_api_tool_executions.run()
        return _response(202, {"data": {"id": "late-upstream-id"}})

    with (
        patch("services.web.tool.executor.tool.requests.request", side_effect=receive_after_timeout) as upstream,
        patch.object(poll_api_tool_execution, "apply_async") as dispatch,
    ):
        response = _run(tool, scene, True)["data"]

    record = ToolExecution.objects.get(uid=response["execution_id"])
    assert response["status"] == record.status == "submit_unknown"
    assert record.updated_at == record.finished_at and record.next_poll_at is None
    assert "poll_snapshot" not in record.context_data
    upstream.assert_called_once()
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
    assert result["data"]["message"] == ""
    assert record.status == "processing"
    assert record.context_data["submit"]["http_status"] == 202
    assert record.context_data["submit"]["response"]["data"]["id"] == "***"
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
    assert record.context_data["poll"]["response"]["data"] == {"status": "SUCCESS", "payload": {"count": 3}}
    assert "old-upstream-id" not in json.dumps(record.context_data)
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
def test_poll_overflow_finishes_as_protocol_failure(async_tool):
    tool, scene = async_tool
    receipt = _response(202, {"data": {"id": "up"}})
    result = UpstreamResponse("application/json", b'{"data":{"status":"SUCCESS","payload":{"report":1e400}}}')
    with patch("services.web.tool.executor.tool.requests.request", side_effect=[receipt, result]):
        record = ToolExecution.objects.get(uid=_run(tool, scene, True)["data"]["execution_id"])
        _due(record)
        poll_execution(record.pk)
    record.refresh_from_db()
    assert record.status == "failed" and "无效的 JSON" in record.message
    assert record.finished_at and record.next_poll_at is None
    assert record.output_data is None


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
    assert record.status == "failed"
    assert record.context_data["poll"]["response"] == {"data": {"sample": 1}}
    assert record.context_data["poll"]["error_type"] == "ApiHttpPayloadError"
    assert "状态字段" in record.message
    assert record.next_poll_at is None and record.output_data is None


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
@pytest.mark.parametrize(
    "interruption",
    [None, "task_soft_timeout", "result_interrupted"],
    ids=["lost-delivery", "gevent-soft-timeout", "gevent-body-deadline"],
)
def test_real_worker_reads_web_snapshot_from_default_queue(async_tool, interruption):
    import threading
    import time
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    from blueapps.core.celery import celery_app
    from django.conf import settings

    from services.web.tool.tasks import (
        poll_api_tool_execution,
        scan_api_tool_executions,
    )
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
            if interruption and len(calls) == 2:
                # 每次都有数据，socket idle timeout 不会中断，也没有积攒够 64 KiB。
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", "65536")
                self.end_headers()
                try:
                    for _ in range(30):
                        self.wfile.write(b" ")
                        self.wfile.flush()
                        time.sleep(0.2)
                except OSError:
                    pass
                return
            self._write_json(200, {"data": {"status": "SUCCESS", "payload": {"count": 7}}})

        def log_message(self, *args):
            pass

    def wait_for_record(record, ready):
        deadline = time.monotonic() + settings.CELERY_TEST_TASK_TIMEOUT
        while time.monotonic() < deadline:
            record.refresh_from_db()
            if ready(record):
                return
            time.sleep(0.05)
        pytest.fail(f"Worker did not reach expected execution state: {record.status}")

    worker_env = {
        "BKAPP_API_TOOL_POLL_HTTP_TIMEOUT": "2" if interruption == "result_interrupted" else "12",
        "BKAPP_API_TOOL_POLL_TASK_SOFT_TIME_LIMIT": "2" if interruption == "task_soft_timeout" else "8",
        "BKAPP_API_TOOL_POLL_TASK_TIME_LIMIT": "15",
    }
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
            with using_test_broker(queue_name=queue):
                if interruption is None:
                    scan_api_tool_executions.run()
                    with celery_app.connection_for_read() as broker, broker.channel() as channel:
                        # 从 RabbitMQ 取走第一条消息，模拟早 ACK 后 Worker 在写入前退出。
                        message = celery_app.amqp.queues[queue].bind(channel).get(no_ack=True)
                        assert message is not None
                        assert message.headers["task"] == poll_api_tool_execution.name
                    record.refresh_from_db()
                    assert record.status == "processing" and record.next_poll_at > timezone.now()
                    # 模拟度过短租约，不等待默认三个扫描周期。
                    _due(record)

                with running_worker_process(
                    queue_name=queue,
                    include_modules=("services.web.tool.tasks",),
                    extra_env=worker_env,
                    enable_special_handlers=False,
                    pool="gevent",
                    log_scene="api-tool-poll",
                ):
                    with patch("services.web.tool.tasks.cache.add", return_value=True):
                        scan_api_tool_executions.run()
                    if interruption:
                        started = time.monotonic()
                        worker_lock = f"celery:poll_api_tool_execution:{record.pk}"
                        wait_for_record(
                            record,
                            lambda execution: execution.context_data.get("poll", {}).get("outcome") == interruption
                            and cache.get(worker_lock) is None,
                        )
                        assert time.monotonic() - started < 6
                        assert record.status == "processing" and not record.attachments.exists()
                        _due(record)
                        with patch("services.web.tool.tasks.cache.add", return_value=True):
                            scan_api_tool_executions.run()
                    wait_for_record(record, lambda execution: execution.finished_at is not None)
            assert record.status == "succeeded"
            assert record.output_data == {"count": 7}
            assert calls == [("POST", "/report", "fixture-original")] + [
                ("GET", "/status/worker-id", "fixture-original")
            ] * (2 if interruption else 1)
        finally:
            server.shutdown()
            gateway.join(timeout=2)


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("status", "expected"),
    [("FAILED", "failed"), ("PENDING", "processing"), (None, "succeeded"), ("SUCCESS", "succeeded")],
)
def test_mixed_poll_obeys_inline_status_before_publishing_attachments(async_tool, status, expected):
    from services.web.tool.async_execution import poll_execution

    tool, scene = async_tool
    receipt = _response(202, {"data": {"id": "fixture-id"}})
    result = {"data": {"payload": {"count": 2}}}
    if status:
        result["data"]["status"] = status
    mixed = UpstreamResponse(
        f"multipart/mixed; boundary={BOUNDARY.decode()}",
        MIXED.replace(b'{"count": 2}', json.dumps(result).encode()),
    )
    with (
        patch("services.web.tool.executor.tool.requests.request", side_effect=[receipt, mixed]),
        patch("services.web.tool.attachments.write_attachment") as write,
        patch("services.web.tool.attachments.delete_attachment") as delete,
    ):
        record = ToolExecution.objects.get(uid=_run(tool, scene, True)["data"]["execution_id"])
        _due(record)
        poll_execution(record.pk)

    record.refresh_from_db()
    assert record.status == expected
    assert write.call_count == 2
    assert record.attachments.count() == (2 if expected == "succeeded" else 0)
    assert delete.call_count == (0 if expected == "succeeded" else 2)
    assert bool(record.next_poll_at) == (expected == "processing")


def test_poll_result_masks_actual_echoes_without_overwriting_short_business_text():
    rules = ApiPollResponse(status_path="status", success_values=["SUCCESS"])
    snapshot = {
        "task_id_path": "task_id",
        "upstream_id": "opaque-id",
        "api_config": {"auth_config": {"config": {"secret_key": "private-key-fixture"}}},
    }
    response = {
        "status": "SUCCESS",
        "data": [
            {"secret_key": "report-key", "token": "report-token", "sent": "fixture authorization"},
            {"X-Private-Auth": "fixture header", "mime": "application/json"},
            "a chart",
        ],
        "token": "a",
        "trace": "protected private-key-fixture trace",
    }
    request = {
        "headers": {
            "Authorization": "fixture authorization",
            "X-Private-Auth": "fixture header",
            "Accept": "application/json",
        },
        "json": {"token": "a"},
    }

    assert _public_poll_result(response, rules, snapshot, request) == {
        "data": [
            {"secret_key": "report-key", "token": "report-token", "sent": "***"},
            {"mime": "application/json"},
            "a chart",
        ],
        "trace": "protected *** trace",
    }


@pytest.mark.parametrize(
    ("authorization", "transmitted"),
    [
        ("Bearer bearer-fixture-value", "bearer-fixture-value"),
        ('Signature signature="ieop-fixture-value"', "ieop-fixture-value"),
    ],
)
def test_poll_result_hides_the_credential_part_of_an_authorization_header(authorization, transmitted):
    rules = ApiPollResponse(status_path="status", success_values=["SUCCESS"])
    snapshot = {"task_id_path": "task_id", "upstream_id": "opaque-id"}

    result = _public_poll_result(
        {"status": "SUCCESS", "audit": {"token": transmitted, "signature": "report-signature"}},
        rules,
        snapshot,
        {"headers": {"Authorization": authorization}},
    )

    assert result == {"audit": {"token": "***", "signature": "report-signature"}}


@pytest.mark.django_db
@pytest.mark.parametrize(("result", "expected"), [({}, "failed"), ({"payload": None}, "succeeded")])
def test_poll_distinguishes_missing_result_from_explicit_null(async_tool, result, expected):
    from services.web.tool.async_execution import poll_execution

    tool, scene = async_tool
    receipt = _response(202, {"data": {"id": "fixture-id"}})
    response = _response(200, {"data": {"status": "SUCCESS", **result}})
    with patch("services.web.tool.executor.tool.requests.request", side_effect=[receipt, response]):
        record = ToolExecution.objects.get(uid=_run(tool, scene, True)["data"]["execution_id"])
        _due(record)
        poll_execution(record.pk)

    record.refresh_from_db()
    assert record.status == expected
    assert record.output_data is None


def test_upstream_error_uses_safe_top_level_message(settings):
    from services.web.tool.async_execution import _upstream_error

    settings.API_TOOL_EXECUTE_DEFAULT_MAX_RETURN_CHAR = 24
    result = {"error": {"message": ""}, "detail": "upstream-id could not complete a lengthy operation"}
    message = _upstream_error(result, {}, {}, upstream_id="upstream-id")
    assert "could not" in message
    assert "upstream-id" not in message
    assert len(message) == 24


@pytest.mark.django_db
@pytest.mark.parametrize(
    "status,body,expected",
    [
        (404, {"data": {"status": "FAILED"}}, "轮询接口返回 404，请检查任务 ID 及轮询地址"),
        (403, {"data": {"status": "FAILED"}, "detail": "denied fixture-original"}, "denied ***"),
        (200, {"data": {"status": "FAILED"}, "error": {"message": "task upstream-fixture failed"}}, "task *** failed"),
    ],
)
def test_terminal_poll_message_is_safe(async_tool, status, body, expected):
    tool, scene = async_tool
    receipt = _response(202, {"data": {"id": "upstream-fixture"}})
    with patch("services.web.tool.executor.tool.requests.request", side_effect=[receipt, _response(status, body)]):
        record = ToolExecution.objects.get(uid=_run(tool, scene, True)["data"]["execution_id"])
        _due(record)
        poll_execution(record.pk)
    record.refresh_from_db()
    assert record.status == "failed"
    assert record.message == expected


@pytest.mark.django_db
def test_submit_diagnostics_retain_error_details_but_not_auth(async_tool):
    tool, scene = async_tool
    details = [{"field": "condition", "reason": "out of range"}]
    body = {"error": {"message": "bad input", "details": details}, "echo": "fixture-original"}
    with patch("services.web.tool.executor.tool.requests.request", return_value=_response(400, body)):
        record = ToolExecution.objects.get(uid=_run(tool, scene, True)["data"]["execution_id"])
    assert record.status == "failed" and record.message == "bad input"
    exchange = record.context_data["submit"]
    assert exchange["request"]["json"] == {"filter": "example"}
    assert "headers" not in exchange["request"]
    assert exchange["http_status"] == 400
    assert exchange["response"]["error"]["details"] == details
    assert "fixture-original" not in json.dumps(record.context_data)


@pytest.mark.django_db
def test_latest_poll_replaces_previous_snapshot_and_preserves_submit(async_tool):
    tool, scene = async_tool
    with patch(
        "services.web.tool.executor.tool.requests.request",
        side_effect=[
            _response(202, {"data": {"id": 7, "count": 7}}),
            _response(200, {"data": {"status": "RUNNING", "progress": 0.4}}),
            requests.ReadTimeout(),
            _response(400, {"error": {"message": "invalid", "details": ["missing field"]}}),
        ],
    ):
        record = ToolExecution.objects.get(uid=_run(tool, scene, True)["data"]["execution_id"])
        _due(record)
        poll_execution(record.pk)
        record.refresh_from_db()
        assert record.context_data["poll"]["outcome"] == "processing"
        assert record.context_data["poll"]["response"]["data"]["progress"] == 0.4
        _due(record)
        poll_execution(record.pk)
        record.refresh_from_db()
        assert record.context_data["poll"]["error_type"] == "ReadTimeout"
        assert record.context_data["poll"]["http_status"] is None
        assert "response" not in record.context_data["poll"]
        _due(record)
        poll_execution(record.pk)
    record.refresh_from_db()
    assert record.status == "processing"
    assert record.context_data["submit"]["response"]["data"] == {"id": "***", "count": 7}
    assert record.context_data["poll"]["response"]["error"]["details"] == ["missing field"]
    assert record.context_data["poll"]["outcome"] == "retryable_upstream_error"
    assert "last_poll" not in record.context_data


@pytest.mark.django_db
def test_non_success_http_can_report_explicit_task_failure(async_tool):
    tool, scene = async_tool
    rules = tool.config["output_config"]["polling"]["poll_response"]
    rules["failure_values"] = ["FAILURE"]
    # 历史配置的错误码白名单不再覆盖明确终态。
    rules["retryable_errors"] = [{"http_status": 500, "error_code": "INTERNAL"}]
    tool.save(update_fields=["config"])
    body = {"data": {"status": "FAILURE"}, "error": {"code": "INTERNAL", "message": "failed private-task"}}
    with patch(
        "services.web.tool.executor.tool.requests.request",
        side_effect=[_response(202, {"data": {"id": "private-task"}}), _response(500, body)],
    ) as upstream:
        record = ToolExecution.objects.get(uid=_run(tool, scene, True)["data"]["execution_id"])
        _due(record)
        poll_execution(record.pk)
        poll_execution(record.pk)
    record.refresh_from_db()
    assert record.status == "failed" and record.message == "failed ***"
    assert record.next_poll_at is None and upstream.call_count == 2
