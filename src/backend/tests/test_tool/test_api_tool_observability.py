# -*- coding: utf-8 -*-
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

import pytest
import requests
from django.core.cache import cache
from django.db import OperationalError, transaction
from django.utils import timezone
from gevent import Timeout
from redis.exceptions import RedisError

from core.monitor import Event, report_event_to_bk_monitor, report_metric_to_bk_monitor
from services.web.tool.constants import (
    ToolExecutionMode,
    ToolExecutionSource,
    ToolExecutionStatus,
)
from services.web.tool.executions import finish_execution
from services.web.tool.models import ToolExecution, ToolExecutionAttachment
from services.web.tool.tasks import poll_api_tool_execution, scan_api_tool_executions
from tests.test_tool.test_api_tool_async import _due, _response
from tests.test_tool.test_api_tool_async import async_tool as _async_tool
from tests.test_tool.test_api_tool_files import UpstreamResponse, _run
from tests.test_tool.test_api_tool_files import file_tool as _file_tool

async_tool = _async_tool
file_tool = _file_tool


@pytest.fixture
def monitor(settings, monkeypatch, request):
    settings.CACHES = {
        "default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache", "LOCATION": request.node.name}
    }
    settings.LOG_EXPORT_STATUS_DATA_ID = 123
    settings.LOG_EXPORT_STATUS_ACCESS_TOKEN = "fixture"
    monkeypatch.setattr(Event, "data_id", 456)
    monkeypatch.setattr(Event, "access_token", "fixture")
    with (
        patch.object(report_metric_to_bk_monitor, "delay") as metric,
        patch.object(report_event_to_bk_monitor, "delay") as event,
    ):
        yield SimpleNamespace(metric=metric, event=event)


def _execution(status, *, due=None, deadline=None, source=ToolExecutionSource.SQUARE, mode=ToolExecutionMode.ASYNC):
    return ToolExecution.objects.create(
        namespace="apitool-observability-private-namespace",
        created_by="fixture-private-actor",
        status=status,
        execution_mode=mode,
        source=source,
        next_poll_at=due,
        deadline_at=deadline or (due + timedelta(minutes=5) if due else None),
        message="fixture-private-message",
        context_data={"poll_snapshot": "fixture-private-credential"},
    )


def _metric_records(monitor):
    return [record for call in monitor.metric.call_args_list for record in call.args[0]["data"]]


def _scan_record(monitor, *, status, dispatched=0, dispatch_failed=0, oldest_due_ms=0):
    records = _metric_records(monitor)
    [record] = [item for item in records if "api_tool_scan_heartbeat" in item["metrics"]]
    dimensions = {key: value for key, value in record["dimension"].items() if key != "job"}
    assert dimensions == {"status": status}
    assert record["metrics"] == {
        "api_tool_scan_heartbeat": 1,
        "api_tool_scan_duration_ms": record["metrics"]["api_tool_scan_duration_ms"],
        "api_tool_scan_dispatched_count": dispatched,
        "api_tool_scan_dispatch_failed_count": dispatch_failed,
        "api_tool_scan_oldest_due_ms": oldest_due_ms,
    }
    assert record["metrics"]["api_tool_scan_duration_ms"] >= 0


def _terminal_records(monitor):
    return [item for item in _metric_records(monitor) if "api_tool_execution_terminal_count" in item["metrics"]]


def _assert_terminal(record, *, source, mode, status, count=1, duration_ms=None):
    dimensions = {key: value for key, value in record["dimension"].items() if key != "job"}
    assert dimensions == {"source": source, "execution_mode": mode, "status": status}
    duration = record["metrics"]["api_tool_execution_total_duration_ms"]
    assert record["metrics"] == {
        "api_tool_execution_terminal_count": count,
        "api_tool_execution_total_duration_ms": duration,
    }
    assert duration >= 0
    if duration_ms is not None:
        assert duration == duration_ms
    assert record["target"] == "bk_audit"


@pytest.mark.django_db
def test_empty_scan_reports_one_heartbeat(monitor):
    with patch.object(poll_api_tool_execution, "apply_async") as dispatch:
        scan_api_tool_executions.run()
    dispatch.assert_not_called()
    monitor.metric.assert_called_once()
    monitor.event.assert_not_called()
    _scan_record(monitor, status="success")


@pytest.mark.django_db
def test_scan_reports_counts_and_oldest_due_from_ordered_dispatch_batch(monitor, settings):
    now = timezone.now()
    settings.API_TOOL_POLL_SCAN_BATCH = 2
    later = _execution(ToolExecutionStatus.PROCESSING, due=now - timedelta(seconds=1))
    oldest = _execution(ToolExecutionStatus.PROCESSING, due=now - timedelta(milliseconds=2500))
    outside_batch = _execution(ToolExecutionStatus.PROCESSING, due=now)
    with (
        patch("services.web.tool.tasks.timezone.now", return_value=now),
        patch("services.web.tool.tasks.cache.add", return_value=True),
        patch.object(
            poll_api_tool_execution, "apply_async", side_effect=[RuntimeError("fixture-private"), None]
        ) as dispatch,
    ):
        scan_api_tool_executions.run()

    assert [call.kwargs["args"] for call in dispatch.call_args_list] == [(oldest.pk,), (later.pk,)]
    later.refresh_from_db()
    oldest.refresh_from_db()
    outside_batch.refresh_from_db()
    assert later.next_poll_at > now
    assert oldest.next_poll_at == now - timedelta(milliseconds=2500)
    assert outside_batch.next_poll_at == now
    monitor.metric.assert_called_once()
    monitor.event.assert_not_called()
    _scan_record(monitor, status="success", dispatched=1, dispatch_failed=1, oldest_due_ms=2500)


@pytest.mark.django_db
def test_redis_outage_still_converges_deadlines_and_dispatches_across_batches(monitor, settings):
    settings.API_TOOL_POLL_SCAN_BATCH = 1
    now = timezone.now()
    due = now - timedelta(seconds=1)
    first = _execution(ToolExecutionStatus.PROCESSING, due=due)
    second = _execution(ToolExecutionStatus.PROCESSING, due=due)
    expired = _execution(ToolExecutionStatus.PROCESSING, due=now + timedelta(seconds=1), deadline=now)
    with (
        patch("services.web.tool.tasks.timezone.now", return_value=now),
        patch("services.web.tool.tasks.cache.add", side_effect=RedisError("test cache unavailable")),
        patch.object(poll_api_tool_execution, "apply_async") as dispatch,
    ):
        for _ in range(3):
            scan_api_tool_executions.run()

    assert [call.kwargs["args"] for call in dispatch.call_args_list] == [(first.pk,), (second.pk,)]
    expired.refresh_from_db()
    assert expired.status == "timed_out" and expired.next_poll_at is None and expired.finished_at == now


@pytest.mark.django_db
def test_failed_send_cannot_restore_due_after_early_worker_reschedules(monitor):
    now = timezone.now()
    record = _execution(ToolExecutionStatus.PROCESSING, due=now)
    new_due = now + timedelta(seconds=11)

    def send(args):
        assert args == (record.pk,)
        ToolExecution.objects.filter(pk=record.pk).update(next_poll_at=new_due)
        raise RuntimeError("broker acknowledgement lost")

    with (
        patch("services.web.tool.tasks.timezone.now", return_value=now),
        patch("services.web.tool.tasks.cache.add", return_value=True),
        patch.object(poll_api_tool_execution, "apply_async", side_effect=send),
    ):
        scan_api_tool_executions.run()
    record.refresh_from_db()
    assert record.next_poll_at == new_due


@pytest.mark.django_db
def test_two_scans_with_same_due_snapshot_publish_one_message(monitor):
    from services.web.tool.execution_state import claim_poll_dispatch

    now = timezone.now()
    record = _execution(ToolExecutionStatus.PROCESSING, due=now)

    def overlapping_claim(pk, due_at, claimed_at):
        with patch("services.web.tool.tasks.claim_poll_dispatch", wraps=claim_poll_dispatch):
            scan_api_tool_executions.run()
        return claim_poll_dispatch(pk, due_at, claimed_at)

    with (
        patch("services.web.tool.tasks.timezone.now", return_value=now),
        patch("services.web.tool.tasks.cache.add", return_value=True),
        patch("services.web.tool.tasks.claim_poll_dispatch", side_effect=overlapping_claim),
        patch.object(poll_api_tool_execution, "apply_async") as dispatch,
    ):
        scan_api_tool_executions.run()
    dispatch.assert_called_once_with(args=(record.pk,))


@pytest.mark.django_db
def test_database_failure_reports_safe_event_and_preserves_original_exception(monitor):
    database_error = OperationalError("fixture-private SQL with credential")
    with (
        patch.object(ToolExecution.objects, "filter", side_effect=database_error),
        patch.object(poll_api_tool_execution, "apply_async") as dispatch,
        pytest.raises(OperationalError) as raised,
    ):
        scan_api_tool_executions.run()

    assert raised.value is database_error
    dispatch.assert_not_called()
    _scan_record(monitor, status="failed")
    monitor.metric.assert_called_once()
    monitor.event.assert_called_once()
    [event] = monitor.event.call_args.args[0]["data"]
    assert event["event_name"] == "api_tool_scan_failed"
    assert event["target"] == ""
    assert {key: value for key, value in event["dimension"].items() if key != "job"} == {"error_code": "database_error"}
    assert "fixture-private" not in str(event)

    monitor.metric.side_effect = monitor.event.side_effect = RuntimeError("fixture monitor broker error")
    with (
        patch.object(ToolExecution.objects, "filter", side_effect=database_error),
        patch.object(cache, "add", return_value=True),
        pytest.raises(OperationalError) as raised,
    ):
        scan_api_tool_executions.run()
    assert raised.value is database_error


@pytest.mark.django_db
def test_scan_abandonment_aggregates_every_committed_terminal_even_beyond_dispatch_limit(
    monitor, settings, django_capture_on_commit_callbacks
):
    settings.API_TOOL_POLL_SCAN_BATCH = 1
    now = timezone.now()
    due = now - timedelta(seconds=1)
    first = _execution(ToolExecutionStatus.SUBMITTING, due=due)
    second = _execution(ToolExecutionStatus.SUBMITTING, due=due)
    debug = _execution(ToolExecutionStatus.SUBMITTING, due=due, source=ToolExecutionSource.DEBUG)
    future = _execution(ToolExecutionStatus.SUBMITTING, due=now + timedelta(seconds=1))
    ToolExecution.objects.filter(pk__in=(first.pk, second.pk, debug.pk)).update(created_at=now - timedelta(seconds=3))
    with (
        patch("services.web.tool.tasks.timezone.now", return_value=now),
        patch.object(poll_api_tool_execution, "apply_async") as dispatch,
        django_capture_on_commit_callbacks(execute=True),
    ):
        scan_api_tool_executions.run()
        scan_api_tool_executions.run()
        assert not _terminal_records(monitor)
        assert not finish_execution(first, ToolExecutionStatus.FAILED, expected=ToolExecutionStatus.SUBMITTING)
    dispatch.assert_not_called()
    for record in (first, second, debug):
        record.refresh_from_db()
        assert record.status == "submit_unknown" and record.next_poll_at is None and record.finished_at == now
    future.refresh_from_db()
    assert future.status == "submitting"
    terminal_records = _terminal_records(monitor)
    assert len(terminal_records) == 3
    for record, source in zip(terminal_records, ("square", "square", "debug")):
        _assert_terminal(record, source=source, mode="async", status="submit_unknown", duration_ms=3000)
    assert monitor.metric.call_count == 4  # 三批各自提交，一个扫描拿到短锁
    monitor.event.assert_not_called()


@pytest.mark.django_db
def test_terminal_rollbacks_nonterminal_writes_and_stale_publishers_have_no_sample(
    monitor, django_capture_on_commit_callbacks
):
    execution = _execution(
        ToolExecutionStatus.PROCESSING, source=ToolExecutionSource.DEBUG, mode=ToolExecutionMode.SYNC
    )
    with django_capture_on_commit_callbacks(execute=True):
        with transaction.atomic():
            assert finish_execution(execution, ToolExecutionStatus.FAILED)
            transaction.set_rollback(True)
        execution.refresh_from_db()
        assert execution.status == "processing" and execution.finished_at is None
        assert not finish_execution(execution, ToolExecutionStatus.PROCESSING)
        assert not finish_execution(execution, ToolExecutionStatus.SUBMIT_UNKNOWN)
        assert finish_execution(execution, ToolExecutionStatus.SUCCEEDED)
        assert not finish_execution(execution, ToolExecutionStatus.FAILED)
        assert not finish_execution(execution, ToolExecutionStatus.FAILED, expected=ToolExecutionStatus.SUCCEEDED)
        monitor.metric.assert_not_called()

    execution.refresh_from_db()
    assert execution.status == "succeeded"
    assert execution.updated_at == execution.finished_at and execution.next_poll_at is None
    [terminal] = _terminal_records(monitor)
    _assert_terminal(terminal, source="debug", mode="sync", status="succeeded")
    monitor.metric.assert_called_once()
    monitor.event.assert_not_called()


@pytest.mark.django_db
def test_web_incomplete_and_poll_terminal_reports(async_tool, monitor, django_capture_on_commit_callbacks):
    tool, scene = async_tool
    with (
        django_capture_on_commit_callbacks(execute=True),
        patch(
            "services.web.tool.executor.tool.requests.request",
            side_effect=[
                requests.ReadTimeout("fixture-private-receipt"),
                _response(202, {"data": {"id": "fixture-upstream-id"}}),
                _response(200, {"data": {"status": "RUNNING"}}),
                _response(200, {"data": {"status": "SUCCESS", "payload": {"count": 7}}}),
            ],
        ) as upstream,
    ):
        abandoned = _run(tool, scene, True)["data"]
        accepted = _run(tool, scene, True)["data"]
        assert abandoned["status"] == "submit_unknown" and accepted["status"] == "processing"
        execution = ToolExecution.objects.get(uid=accepted["execution_id"])
        _due(execution)
        poll_api_tool_execution.run(execution.pk)
        poll_api_tool_execution.run(execution.pk)
        _due(execution)
        poll_api_tool_execution.run(execution.pk)
        poll_api_tool_execution.run(execution.pk)
        monitor.metric.assert_not_called()
    assert upstream.call_count == 4
    assert [
        item["dimension"]["outcome"] for item in _metric_records(monitor) if "api_tool_stage_count" in item["metrics"]
    ] == ["processing", "succeeded"]
    abandoned_metric, succeeded_metric = _terminal_records(monitor)
    _assert_terminal(abandoned_metric, source="square", mode="async", status="submit_unknown")
    _assert_terminal(succeeded_metric, source="square", mode="async", status="succeeded")
    monitor.event.assert_not_called()


@pytest.mark.django_db
def test_sync_observes_only_persisted_execution_and_ignores_monitor_delivery_failure(
    file_tool, monitor, django_capture_on_commit_callbacks
):
    tool, scene = file_tool
    monitor.metric.side_effect = RuntimeError("fixture monitor broker error")
    with (
        django_capture_on_commit_callbacks(execute=True),
        patch(
            "services.web.tool.executor.tool.requests.request",
            side_effect=[_response(200, {"count": 7}), _response(200, {"count": 8})],
        ),
    ):
        unrecorded = _run(tool, scene, False)["data"]
        recorded = _run(tool, scene, True)["data"]
        monitor.metric.assert_not_called()
    assert unrecorded["result"] == {"count": 7} and recorded["result"] == {"count": 8}
    assert ToolExecution.objects.get(tool_uid=tool.uid).status == "succeeded"
    monitor.metric.assert_called_once()
    [terminal] = _terminal_records(monitor)
    _assert_terminal(terminal, source="square", mode="sync", status="succeeded")
    monitor.event.assert_not_called()


@pytest.mark.usefixtures("fast_transactional_db")
def test_commit_interruption_before_callback_keeps_published_object(file_tool, monitor):
    from billiard.exceptions import SoftTimeLimitExceeded

    from services.web.tool.executions import PendingAttachments

    tool, scene = file_tool
    response = UpstreamResponse("application/pdf", b"fixture file")
    with (
        patch.object(PendingAttachments, "_mark_committed", side_effect=SoftTimeLimitExceeded()),
        patch("services.web.tool.executor.tool.requests.request", return_value=response),
        patch("services.web.tool.attachments.write_attachment") as write,
        patch("services.web.tool.attachments.delete_attachment") as delete,
        pytest.raises(SoftTimeLimitExceeded),
    ):
        _run(tool, scene, True)
    record = ToolExecution.objects.get(tool_uid=tool.uid)
    assert record.status == "succeeded" and record.attachments.get().storage_key == write.call_args.args[0]
    delete.assert_not_called()


@pytest.mark.usefixtures("fast_transactional_db")
@pytest.mark.parametrize("tool_fixture", ["file_tool", "async_tool"])
@pytest.mark.parametrize("committed", [False, True], ids=["during-write", "during-report"])
def test_attachment_cleanup_respects_commit_when_interrupted(tool_fixture, committed, request, monitor, monkeypatch):
    tool, scene = request.getfixturevalue(tool_fixture)
    stored = {}
    interruption = Timeout()
    response = UpstreamResponse("application/pdf", b"fixture file", disposition='attachment; filename="report.pdf"')
    assert transaction.get_autocommit()

    def write(key, file, *, storage):
        stored[key] = file.read()

    if committed:
        monitor.metric.side_effect = interruption
    else:
        bulk_create = ToolExecutionAttachment.objects.bulk_create

        def interrupted_write(*args, **kwargs):
            bulk_create(*args, **kwargs)
            raise interruption

        monkeypatch.setattr(ToolExecutionAttachment.objects, "bulk_create", interrupted_write)

    with (
        patch("services.web.tool.executor.tool.requests.request") as upstream,
        patch("services.web.tool.attachments.write_attachment", side_effect=write),
        patch("services.web.tool.attachments.delete_attachment", side_effect=stored.pop) as delete,
    ):
        if tool_fixture == "async_tool":
            upstream.return_value = _response(202, {"data": {"id": "fixture-upstream-id"}})
            accepted = _run(tool, scene, True)["data"]
            execution = ToolExecution.objects.get(uid=accepted["execution_id"])
            _due(execution)
        upstream.return_value = response
        with pytest.raises(Timeout) as raised:
            if tool_fixture == "async_tool":
                poll_api_tool_execution.run(execution.pk)
            else:
                _run(tool, scene, True)

    assert raised.value is interruption
    execution = ToolExecution.objects.get(tool_uid=tool.uid)
    if committed:
        monitor.metric.assert_called_once()
        assert execution.status == ToolExecutionStatus.SUCCEEDED
        attachment = execution.attachments.get()
        assert stored == {attachment.storage_key: b"fixture file"}
        delete.assert_not_called()
    else:
        monitor.metric.assert_not_called()
        assert execution.status == ToolExecutionStatus.PROCESSING
        assert not execution.attachments.exists()
        assert not stored
        delete.assert_called_once()

    if tool_fixture == "file_tool":
        assert execution.next_poll_at is None
        assert execution.deadline_at > execution.created_at
        monitor.metric.side_effect = None
        with (
            patch("services.web.tool.tasks.timezone.now", return_value=execution.deadline_at),
            patch.object(poll_api_tool_execution, "apply_async") as dispatch,
            patch("services.web.tool.executor.tool.requests.request") as retry,
        ):
            scan_api_tool_executions.run()
        dispatch.assert_not_called()
        retry.assert_not_called()
        execution.refresh_from_db()
        if committed:
            assert execution.status == ToolExecutionStatus.SUCCEEDED
            assert execution.attachments.get().storage_key in stored
        else:
            assert execution.status == ToolExecutionStatus.TIMED_OUT
        assert len(_terminal_records(monitor)) == 1


@pytest.mark.usefixtures("fast_transactional_db")
def test_hidden_sync_upload_loses_to_timeout_and_discards_unpublished_file(file_tool, monitor, settings):
    tool, scene = file_tool

    def scan_during_upload(*args, **kwargs):
        record = ToolExecution.objects.get(tool_uid=tool.uid)
        assert not record.context_data["history_visible"]
        assert record.deadline_at > record.created_at + timedelta(seconds=settings.API_TOOL_EXECUTE_DEFAULT_TIMEOUT)
        with patch("services.web.tool.tasks.timezone.now", return_value=record.deadline_at) as clock:
            clock.return_value -= timedelta(seconds=1)
            scan_api_tool_executions.run()
            record.refresh_from_db()
            assert record.status == "processing"
            clock.return_value = record.deadline_at
            scan_api_tool_executions.run()
            scan_api_tool_executions.run()

    with (
        patch.object(cache, "add", return_value=True),
        patch.object(poll_api_tool_execution, "apply_async") as dispatch,
        patch(
            "services.web.tool.executor.tool.requests.request",
            return_value=UpstreamResponse("application/pdf", b"file"),
        ) as upstream,
        patch("services.web.tool.attachments.write_attachment", side_effect=scan_during_upload) as write,
        patch("services.web.tool.attachments.delete_attachment") as delete,
    ):
        _run(tool, scene, False)
    upstream.assert_called_once()
    dispatch.assert_not_called()
    delete.assert_called_once()
    assert delete.call_args.args[0] == write.call_args.args[0]
    record = ToolExecution.objects.get(tool_uid=tool.uid)
    assert record.status == "timed_out" and record.finished_at == record.deadline_at
    assert record.message == "本地执行超时，上游结果未知"
    assert not record.attachments.exists()
    [terminal] = _terminal_records(monitor)
    _assert_terminal(terminal, source="square", mode="sync", status="timed_out")


@pytest.mark.django_db
def test_scan_recovers_only_old_sync_debug_without_deadline(monitor, django_capture_on_commit_callbacks):
    now = timezone.now()
    old, recent = [
        _execution(ToolExecutionStatus.PROCESSING, source=ToolExecutionSource.DEBUG, mode=ToolExecutionMode.SYNC)
        for _ in range(2)
    ]
    ToolExecution.objects.filter(pk=old.pk).update(created_at=now - timedelta(days=1))
    with (
        patch("services.web.tool.tasks.timezone.now", return_value=now),
        django_capture_on_commit_callbacks(execute=True),
    ):
        scan_api_tool_executions.run()
        assert not _terminal_records(monitor)
    old.refresh_from_db()
    recent.refresh_from_db()
    assert old.status == "timed_out" and recent.status == "processing"
    [terminal] = _terminal_records(monitor)
    _assert_terminal(terminal, source="debug", mode="sync", status="timed_out", duration_ms=86400000)


@pytest.mark.django_db
def test_missing_poll_result_emits_only_bounded_protocol_failure_fields(
    async_tool, monitor, django_capture_on_commit_callbacks
):
    tool, scene = async_tool
    with (
        django_capture_on_commit_callbacks(execute=True),
        patch("services.web.tool.async_execution.logger.warning") as warning,
        patch(
            "services.web.tool.executor.tool.requests.request",
            side_effect=[
                _response(202, {"data": {"id": "private-upstream-id"}}),
                _response(200, {"data": {"status": "SUCCESS", "message": "private-poll-message"}}),
            ],
        ),
    ):
        record = ToolExecution.objects.get(uid=_run(tool, scene, True)["data"]["execution_id"])
        _due(record)
        poll_api_tool_execution.run(record.pk)
        poll_api_tool_execution.run(record.pk)

    warning.assert_called_once()
    fields = warning.call_args.kwargs["extra"]
    assert fields["execution_uid"] == str(record.uid)
    assert fields["outcome"] == "protocol_error"
    assert fields["upstream_http_status"] == 200
    assert fields["error_type"] == "ApiHttpPayloadError"
    assert "private-" not in str(warning.call_args)
    record.refresh_from_db()
    assert record.status == "failed"
    (stage,) = [item for item in _metric_records(monitor) if "api_tool_stage_count" in item["metrics"]]
    assert stage["metrics"] == {"api_tool_stage_count": 1}
    assert {key: value for key, value in stage["dimension"].items() if key != "job"} == {
        "stage": "poll_outcome",
        "outcome": "protocol_error",
    }
    monitor.event.assert_not_called()


@pytest.mark.django_db
def test_expired_before_request_only_reports_terminal(monitor, django_capture_on_commit_callbacks):
    now = timezone.now()
    record = _execution(ToolExecutionStatus.PROCESSING, due=now, deadline=now)
    with django_capture_on_commit_callbacks(execute=True), patch(
        "services.web.tool.executor.tool.requests.request"
    ) as request:
        poll_api_tool_execution.run(record.pk)
        poll_api_tool_execution.run(record.pk)
    request.assert_not_called()
    (terminal,) = _terminal_records(monitor)
    assert terminal["dimension"]["status"] == "timed_out"
    assert not any("api_tool_stage_count" in item["metrics"] for item in _metric_records(monitor))


@pytest.mark.django_db
@pytest.mark.parametrize(
    "status,body",
    [
        (502, b"<html>Bad Gateway</html>"),
        (503, b""),
        (404, b'{"error":{"message":"missing"}}'),
        (500, b'{"data":{"status":"SUCCESS","payload":1}}'),
        (200, b'{"result":false,"code":500,"message":"unavailable"}'),
    ],
)
def test_poll_recovery_preserves_receipt_and_reports_once(
    async_tool, monitor, django_capture_on_commit_callbacks, status, body
):
    tool, scene = async_tool
    response = UpstreamResponse("text/html" if body.startswith(b"<") else "application/json", body)
    response.status_code = status
    with (
        django_capture_on_commit_callbacks(execute=True),
        patch("services.web.tool.async_execution.logger.info") as log,
        patch(
            "services.web.tool.executor.tool.requests.request",
            side_effect=[
                _response(202, {"data": {"id": "private-task"}}),
                response,
                _response(200, {"data": {"status": "SUCCESS", "payload": {"count": 3}}}),
            ],
        ) as upstream,
    ):
        record = ToolExecution.objects.get(uid=_run(tool, scene, True)["data"]["execution_id"])
        deadline = record.deadline_at
        _due(record)
        poll_api_tool_execution.run(record.pk)
        record.refresh_from_db()
        assert record.status == "processing" and record.output_data is None
        assert timezone.now() < record.next_poll_at <= record.deadline_at == deadline
        assert record.context_data["poll"]["http_status"] == status
        assert log.call_args.kwargs["extra"]["upstream_http_status"] == status
        assert "private-task" not in str(log.call_args)
        _due(record)
        poll_api_tool_execution.run(record.pk)
        poll_api_tool_execution.run(record.pk)
    record.refresh_from_db()
    assert record.status == "succeeded"
    assert upstream.call_count == 3
    for call in upstream.call_args_list[1:]:
        assert call.kwargs["url"] == "https://files.example.invalid/status/private-task"
    assert [
        item["dimension"]["outcome"] for item in _metric_records(monitor) if "api_tool_stage_count" in item["metrics"]
    ] == ["retryable_upstream_error", "succeeded"]
    assert len(_terminal_records(monitor)) == 1
