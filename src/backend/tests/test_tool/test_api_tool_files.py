# -*- coding: utf-8 -*-
from unittest.mock import patch

import pytest
import requests

from services.web.scene.constants import (
    BindingType,
    PanelStatus,
    ResourceVisibilityType,
)
from services.web.scene.models import ResourceBinding, ResourceBindingScene, Scene
from services.web.tool import resources
from services.web.tool.models import Tool, ToolExecution, ToolExecutionAttachment

BOUNDARY = b"report-boundary"
MIXED = b"\r\n".join(
    [
        b"--" + BOUNDARY,
        b"Content-Disposition: inline",
        b"Content-Type: application/json",
        b"",
        b'{"count": 2}',
        b"--" + BOUNDARY,
        b'Content-Disposition: attachment; filename="report.md"',
        b"Content-Type: text/markdown",
        b"",
        b"# Report",
        b"--" + BOUNDARY,
        b'Content-Disposition: attachment; filename="data.json"',
        b"Content-Type: application/json",
        b"",
        b'{"sample": true}',
        b"--" + BOUNDARY + b"--",
        b"",
    ]
)
NAMESPACE = "api-tool-file-test"
USER = "api-file-tester"


class UpstreamResponse(requests.Response):
    def __init__(self, content_type, body, *, disposition=None, fail_after=None):
        super().__init__()
        self.status_code = 200
        self.headers["Content-Type"] = content_type
        self.encoding = requests.utils.get_encoding_from_headers(self.headers)
        if disposition is not None:
            self.headers["Content-Disposition"] = disposition
        self.body = body
        self.fail_after = fail_after
        self.closed = False

    def iter_content(self, chunk_size=1024, decode_unicode=False):
        for start in range(0, len(self.body), 11):
            if self.fail_after is not None and start >= self.fail_after:
                raise requests.exceptions.ChunkedEncodingError("synthetic break")
            yield self.body[start : start + 11]

    def close(self):
        self.closed = True


@pytest.fixture
def file_tool():
    scene = Scene.objects.create(name="APITool report files")
    tool = Tool.objects.create(
        namespace=NAMESPACE,
        name="Report files",
        version=1,
        tool_type="api",
        status=PanelStatus.PUBLISHED,
        config={
            "api_config": {
                "method": "POST",
                "url": "https://files.example.invalid/report",
                "headers": [],
                "auth_config": {"method": "none"},
            },
            "input_variable": [
                {
                    "raw_name": "condition",
                    "var_name": "filter",
                    "display_name": "Condition",
                    "field_category": "input",
                    "position": "body",
                    "is_show": True,
                    "required": True,
                }
            ],
            "output_config": {"enable_grouping": False},
        },
    )
    binding = ResourceBinding.objects.create(
        resource_type=ResourceVisibilityType.TOOL, resource_id=str(tool.uid), binding_type=BindingType.SCENE_BINDING
    )
    ResourceBindingScene.objects.create(scene=scene, binding=binding)
    with (
        patch("services.web.tool.resources.get_request_username", return_value=USER),
        patch("services.web.tool.resource_execution.get_request_username", return_value=USER),
        patch("services.web.common.scope_permission.Permission") as permission,
        patch("services.web.tool.resources.recent_tool_usage_manager.record_usage"),
        patch("services.web.tool.attachments.private_attachment_storage") as verified_storage,
    ):
        verified_storage.return_value._full_path.side_effect = lambda key: f"fixture-root/{key}"
        permission.return_value.is_allowed.return_value = True
        yield tool, scene


def _run(tool, scene, record_history):
    return resources.WebExecuteTool().request(
        {
            "namespace": NAMESPACE,
            "uid": tool.uid,
            "scope_type": "scene",
            "scope_id": str(scene.scene_id),
            "record_history": record_history,
            "params": {"tool_variables": [{"raw_name": "condition", "value": "example"}]},
        }
    )


@pytest.mark.django_db
def test_sync_mixed_response_publishes_all_files_under_one_execution(file_tool):
    tool, scene = file_tool
    response = UpstreamResponse(f"multipart/mixed; boundary={BOUNDARY.decode()}", MIXED)
    with (
        patch("services.web.tool.executor.tool.requests.request", return_value=response) as upstream,
        patch("services.web.tool.attachments.write_attachment", create=True) as write,
    ):
        result = _run(tool, scene, False)
    data = result["data"]
    record = ToolExecution.objects.get(uid=data["execution_id"])
    assert result["tool_type"] == "api"
    assert data["result"] == {"count": 2}
    assert [item["filename"] for item in data["attachments"]] == ["report.md", "data.json"]
    assert record.created_by == USER
    assert record.context_data["history_visible"] is False
    assert record.status == "succeeded"
    assert record.attachments.count() == len(write.call_args_list) == 2
    assert all("storage_key" not in item for item in data["attachments"])
    assert upstream.call_args.kwargs["json"] == {"filter": "example"}
    assert response.closed


@pytest.mark.django_db
def test_multipart_interruption_cleans_unpublished_objects(file_tool):
    tool, scene = file_tool
    response = UpstreamResponse(
        f"multipart/mixed; boundary={BOUNDARY.decode()}", MIXED, fail_after=MIXED.index(b'{"sample":')
    )
    with (
        patch("services.web.tool.executor.tool.requests.request", return_value=response),
        patch("services.web.tool.attachments.write_attachment", create=True) as write,
        patch("services.web.tool.attachments.delete_attachment", create=True) as delete,
    ):
        _run(tool, scene, True)
    record = ToolExecution.objects.get(namespace=NAMESPACE)
    assert record.status == "failed"
    assert record.output_data is None
    assert not ToolExecutionAttachment.objects.filter(execution=record).exists()
    assert write.call_count == delete.call_count == 1
    assert response.closed


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("content_type", "encoding"),
    [
        ("application/json", "utf-8"),
        ("application/json; charset=ISO-8859-1", "iso-8859-1"),
        ("text/plain; charset=ISO-8859-1", "iso-8859-1"),
    ],
)
def test_plain_sync_json_keeps_result_shape_and_history_opt_out(file_tool, content_type, encoding):
    tool, scene = file_tool
    response = UpstreamResponse(content_type, '{"value": "résumé"}'.encode(encoding))
    with patch("services.web.tool.executor.tool.requests.request", return_value=response):
        result = _run(tool, scene, False)
    assert result == {
        "tool_type": "api",
        "data": {"status_code": 200, "result": {"value": "résumé"}, "err_type": "none", "message": ""},
    }
    assert not ToolExecution.objects.filter(namespace=NAMESPACE).exists()


@pytest.mark.django_db
@pytest.mark.parametrize("content_type", ["application/json", "application/problem+json"])
def test_malformed_sync_json_keeps_legacy_error_type_and_fails_history(file_tool, content_type):
    tool, scene = file_tool
    response = UpstreamResponse(content_type, b'{"value":')
    with patch("services.web.tool.executor.tool.requests.request", return_value=response):
        result = _run(tool, scene, True)

    assert result == {
        "tool_type": "api",
        "data": {"status_code": 200, "result": None, "err_type": "non_json_response", "message": '{"value":'},
    }
    record = ToolExecution.objects.get(namespace=NAMESPACE)
    assert record.status == "failed"
    assert record.output_data is None


@pytest.mark.django_db
def test_plain_http_error_keeps_legacy_json_and_records_the_failed_execution(file_tool):
    tool, scene = file_tool
    response = UpstreamResponse("application/json", b'{"reason": "unavailable"}')
    response.status_code = 400
    with patch("services.web.tool.executor.tool.requests.request", return_value=response):
        result = _run(tool, scene, True)
    assert result == {
        "tool_type": "api",
        "data": {"status_code": 400, "result": {"reason": "unavailable"}, "err_type": "none", "message": ""},
    }
    record = ToolExecution.objects.get(namespace=NAMESPACE)
    assert record.status == "failed"
    assert record.finished_at is not None


@pytest.mark.django_db
def test_attachment_publication_discards_group_if_record_is_deleted_while_uploading(file_tool):
    tool, scene = file_tool
    response = UpstreamResponse(f"multipart/mixed; boundary={BOUNDARY.decode()}", MIXED)

    def delete_parent(*args, **kwargs):
        record = ToolExecution.objects.filter(namespace=NAMESPACE).first()
        if record is not None:
            record.delete()

    with (
        patch("services.web.tool.executor.tool.requests.request", return_value=response),
        patch("services.web.tool.attachments.write_attachment", side_effect=delete_parent) as write,
        patch("services.web.tool.attachments.delete_attachment") as delete,
    ):
        result = _run(tool, scene, True)
    assert result["data"]["err_type"] == "request_error"
    assert not ToolExecutionAttachment.objects.exists()
    assert {call.args[0] for call in write.call_args_list} == {call.args[0] for call in delete.call_args_list}


def test_bkrepo_upload_reuses_nonempty_root_and_emits_known_zero_length(caplog):
    import logging
    from tempfile import SpooledTemporaryFile

    from bkstorages.backends.bkrepo import BKRepoStorage

    from services.web.tool import attachments

    storage = BKRepoStorage(
        root_path="private-root",
        username="sample-owner",
        password="fixture-only",
        project_id="project",
        bucket="private",
        endpoint_url="https://repo.example.invalid",
    )
    captured = []
    session = storage.client.get_client()

    def fake_put(url, *, headers, data, timeout):
        prepared = session.prepare_request(requests.Request("PUT", url, headers=headers, data=data))
        captured.append((prepared.headers["Content-Length"], prepared.url))
        response = requests.Response()
        response.status_code = 200
        response.request = prepared
        response._content = b'{"code":0,"data":{}}'
        return response

    with (
        patch("services.web.tool.attachments.LogExportStorage", return_value=storage),
        patch.object(storage.client, "get_bucket_metadata", return_value={"public": False}),
        patch.object(session, "put", side_effect=fake_put),
        caplog.at_level(logging.INFO, logger="bkstorages.backends.bkrepo"),
    ):
        verified = attachments.private_attachment_storage()
        key = attachments.attachment_key("execution", "file", storage=verified)
        with SpooledTemporaryFile(max_size=4, mode="w+b") as spool:
            attachments.write_attachment(key, spool, storage=verified)
            spool.write(b"large-text")
            attachments.write_attachment(key, spool, storage=verified)

    assert captured == [
        ("0", "https://repo.example.invalid/generic/project/private/private-root/api_tool_attachments/execution/file"),
        ("10", "https://repo.example.invalid/generic/project/private/private-root/api_tool_attachments/execution/file"),
    ]
    assert not any("Authorization:" in entry.message for entry in caplog.records)


@pytest.mark.parametrize(
    "content_type,body,disposition,expected",
    [
        ("application/json", b'{"sample":1}', 'attachment; filename="data.json"', "files"),
        ("application/pdf", b"%PDF-sample", None, "files"),
        (f"multipart/mixed; boundary={BOUNDARY.decode()}", MIXED, None, "mixed"),
    ],
)
def test_streaming_http_parser_supports_file_and_mixed_shapes(content_type, body, disposition, expected):
    from services.web.tool.executor.http_response import parse_http_payload

    response = UpstreamResponse(content_type, body, disposition=disposition)
    payload = parse_http_payload(response)
    assert payload.kind == expected
    assert payload.attachments


@pytest.mark.parametrize(
    "body,disposition,prefer_json,expected",
    [
        (b'{"count":1}', None, True, "json"),
        (b'{"count":1}', None, False, "files"),
        (b'{"count":1}', 'attachment; filename="report.txt"', True, "files"),
        (b'{"n":NaN}', None, True, "files"),
        (b'report', None, True, "files"),
        (b'', None, True, "files"),
        (b'{"content":"over size cap"}', None, True, "files"),
    ],
)
def test_streaming_http_parser_can_prefer_bounded_plain_text_json(settings, body, disposition, prefer_json, expected):
    from services.web.tool.executor.http_response import parse_http_payload

    settings.API_TOOL_HTTP_MAX_JSON_BYTES = 12
    response = UpstreamResponse("text/plain; charset=UTF-8", body, disposition=disposition)
    uploaded = []
    payload = parse_http_payload(
        response, legacy_sync_json=prefer_json, on_file=lambda file, metadata: uploaded.append(file.read())
    )

    assert payload.kind == expected
    if expected == "json":
        assert payload.result == {"count": 1}
        assert uploaded == []
    else:
        assert payload.attachments[0]["size_bytes"] == len(body)
        assert uploaded == [body]


def test_plain_text_json_preference_keeps_file_fallback_bounded(settings):
    from services.web.tool.executor.http_response import (
        ApiHttpPayloadError,
        parse_http_payload,
    )

    settings.API_TOOL_ATTACHMENT_MAX_FILE_BYTES = 4
    payload = parse_http_payload(UpstreamResponse("text/plain", b'{"count":1}'), legacy_sync_json=True)
    assert payload.result == {"count": 1}
    with pytest.raises(ApiHttpPayloadError, match="大小超出限制"):
        parse_http_payload(UpstreamResponse("text/plain", b"long report"), legacy_sync_json=True)


@pytest.mark.parametrize("media_type", ["application/json", "application/problem+json"])
def test_sync_parser_honors_http_charset_and_legacy_json_failure(media_type):
    from services.web.tool.executor.http_response import parse_http_payload

    content_type = f"{media_type}; charset=ISO-8859-1"
    valid = parse_http_payload(
        UpstreamResponse(content_type, '{"value": "résumé"}'.encode("iso-8859-1")), legacy_sync_json=True
    )
    assert valid.result == {"value": "résumé"}
    malformed = '{"value": "résumé"'
    invalid = parse_http_payload(UpstreamResponse(content_type, malformed.encode("iso-8859-1")), legacy_sync_json=True)
    assert invalid.kind is None
    assert invalid.non_json_excerpt == malformed


def test_sync_parser_separates_size_and_non_finite_failures_from_invalid_json(settings):
    from services.web.tool.executor.http_response import (
        ApiHttpPayloadError,
        parse_http_payload,
    )

    settings.API_TOOL_HTTP_MAX_JSON_BYTES = 20
    with pytest.raises(ApiHttpPayloadError, match="无效的 JSON"):
        parse_http_payload(UpstreamResponse("application/json", b'{"value": NaN}'), legacy_sync_json=True)
    with pytest.raises(ApiHttpPayloadError, match="大小超出限制"):
        parse_http_payload(UpstreamResponse("application/json", b"{" + b" " * 21), legacy_sync_json=True)
    with pytest.raises(ApiHttpPayloadError, match="无效的 JSON"):
        parse_http_payload(UpstreamResponse("application/json", b'{"incomplete":'))


def test_streaming_http_parser_rejects_missing_closing_boundary_and_file_size(settings):
    from services.web.tool.executor.http_response import (
        ApiHttpPayloadError,
        parse_http_payload,
    )

    response = UpstreamResponse(
        f"multipart/mixed; boundary={BOUNDARY.decode()}", MIXED.split(b"--" + BOUNDARY + b"--")[0]
    )
    with pytest.raises(ApiHttpPayloadError, match="不完整"):
        parse_http_payload(response)

    settings.API_TOOL_ATTACHMENT_MAX_FILE_BYTES = 3
    response = UpstreamResponse("application/pdf", b"more than three bytes")
    with pytest.raises(ApiHttpPayloadError, match="大小超出限制"):
        parse_http_payload(response)


@pytest.mark.parametrize("repository_metadata", [{"public": True}, {}, {"public": "false"}])
def test_bkrepo_does_not_upload_or_delete_unless_repository_is_verified_private(repository_metadata):
    from tempfile import SpooledTemporaryFile

    from services.web.tool.executions import PendingAttachments
    from services.web.tool.executor.http_response import ApiHttpPayloadError

    with patch("services.web.tool.attachments.LogExportStorage") as storage:
        client = storage.return_value.client
        client.get_bucket_metadata.return_value = repository_metadata
        pending = PendingAttachments(lambda: pytest.fail("A denied file must not create a parent execution"))
        with SpooledTemporaryFile(mode="w+b") as spool, pytest.raises(ApiHttpPayloadError, match="未确认私有"):
            pending.add(spool, {"filename": "file", "size_bytes": 0, "content_type": "text/plain"})
        pending.discard()
    client.upload_fileobj.assert_not_called()
    client.delete_file.assert_not_called()


@pytest.mark.parametrize(
    ("media_type", "filename"),
    [
        ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "report.xlsx"),
        ("application/vnd.openxmlformats-officedocument.wordprocessingml.document", "report.docx"),
        ("application/vnd.openxmlformats-officedocument.presentationml.presentation", "report.pptx"),
        ("application/vnd.ms-excel", "report.xls"),
        ("application/msword", "report.doc"),
    ],
)
def test_office_type_without_attachment_disposition_is_a_file(media_type, filename):
    from services.web.tool.executor.http_response import parse_http_payload

    parsed = parse_http_payload(UpstreamResponse(media_type, b"fixture office file"))

    assert parsed.kind == "files"
    assert parsed.attachments[0]["filename"] == filename


@pytest.mark.parametrize(
    ("value", "segment"), [("fixture17", "fixture17"), ("x/y ?#中文", "x%2Fy%20%3F%23%E4%B8%AD%E6%96%87")]
)
@pytest.mark.django_db
def test_submit_path_parameter_is_one_encoded_segment(file_tool, value, segment):
    from services.web.tool.executor.tool import ApiToolExecutor

    tool, _ = file_tool
    tool.config["api_config"]["url"] += "/{filter}"
    tool.config["input_variable"][0]["position"] = "path"

    request = ApiToolExecutor(tool).prepare_request({"tool_variables": [{"raw_name": "condition", "value": value}]})

    assert request["url"] == f"https://files.example.invalid/report/{segment}"
