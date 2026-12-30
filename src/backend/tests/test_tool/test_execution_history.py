# -*- coding: utf-8 -*-
import logging
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from tempfile import SpooledTemporaryFile
from threading import Thread
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import pytest
from bkstorages.backends.bkrepo import BKRepoStorage
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import resolve
from django.utils import timezone
from rest_framework.test import APIRequestFactory, force_authenticate

from apps.meta.constants import IAM_MANAGER_ROLE
from apps.meta.models import System, SystemRole
from apps.permission.handlers.actions import ActionEnum
from core.exporter.report import ReportDocumentExporter, ReportExportError
from services.web.scene.constants import (
    BindingType,
    PanelStatus,
    ResourceVisibilityType,
    VisibilityScope,
)
from services.web.scene.models import ResourceBinding, ResourceBindingScene, Scene
from services.web.tool import attachments, execution_history
from services.web.tool.models import Tool, ToolExecution, ToolExecutionAttachment

NAMESPACE = "execution-history-test"
OPERATOR = "history-test-alice"
TEST_SPOOL_MEMORY = 1024 * 1024


def _execution(tool, scene, **fields):
    return ToolExecution.objects.create(
        **{
            "namespace": NAMESPACE,
            "created_by": OPERATOR,
            "tool_uid": tool.uid,
            "scope_type": "scene",
            "scope_id": str(scene.scene_id),
            "source": "square",
            "execution_mode": "sync",
            "status": "succeeded",
            "finished_at": timezone.now(),
            **fields,
        }
    )


def _get(path, query=None, namespace=NAMESPACE):
    route_path = f"/api/v1/namespaces/{namespace}/tool/{path}"
    match = resolve(route_path)
    request = APIRequestFactory().get(route_path, query or {})
    force_authenticate(request, user=SimpleNamespace(username=OPERATOR, is_authenticated=True))
    return match.func(request, **match.kwargs)


@pytest.fixture
def history_scope():
    with (
        patch("services.web.common.scope_permission.Permission") as permission,
        patch("services.web.tool.resources.history.get_request_username", return_value=OPERATOR),
    ):
        first = Scene.objects.create(name="visible execution history")
        second = Scene.objects.create(name="unavailable execution history")
        visible = {str(first.scene_id)}
        permission.return_value.is_allowed.side_effect = lambda action, instances, **options: (
            action in (ActionEnum.VIEW_SCENE, ActionEnum.MANAGE_SCENE) and instances[0].id in visible
        )
        permission.return_value.batch_is_allowed.side_effect = lambda actions, groups: {
            group[0].id: {
                action.id: permission.return_value.is_allowed.side_effect(action, group) for action in actions
            }
            for group in groups
        }
        permission.return_value.has_action_any_permission.side_effect = (
            lambda action: action == ActionEnum.MANAGE_PLATFORM
        )
        tool = Tool.objects.create(
            namespace=NAMESPACE,
            name="Execution history tool",
            version=1,
            tool_type="api",
            status=PanelStatus.PUBLISHED,
            config={
                "input_variable": [{"raw_name": "visible", "is_show": True}, {"raw_name": "secret", "is_show": False}]
            },
        )
        binding = ResourceBinding.objects.create(
            resource_type=ResourceVisibilityType.TOOL,
            resource_id=tool.uid,
            binding_type=BindingType.PLATFORM_BINDING,
            visibility_type=VisibilityScope.SPECIFIC_SCENES,
        )
        ResourceBindingScene.objects.bulk_create(
            [ResourceBindingScene(binding=binding, scene=scene) for scene in (first, second)]
        )
        yield tool, first, second, visible


@pytest.mark.django_db
def test_platform_admin_cannot_read_scene_debug_after_losing_scene_management(history_scope):
    tool, first, _, visible = history_scope
    binding = ResourceBinding.objects.get(resource_type=ResourceVisibilityType.TOOL, resource_id=tool.uid)
    binding.binding_type = BindingType.SCENE_BINDING
    binding.save(update_fields=["binding_type"])
    records = [_execution(tool, first, source="debug", tool_uid=uid) for uid in ("", tool.uid)]
    assert _get("executions/", {"source": "debug"}).data["total"] == 2
    visible.clear()
    assert _get("executions/", {"source": "debug"}).data["total"] == 0
    for record in records:
        assert _get(f"executions/{record.uid}/").status_code == 404


@pytest.mark.django_db
def test_execution_list_filters_permissions_and_hidden_history_before_pagination(history_scope):
    tool, first, second, visible = history_scope
    allowed = _execution(tool, first)
    _execution(tool, first, context_data={"history_visible": False})
    _execution(tool, first, created_by="unrelated-user")
    _execution(tool, first, namespace="another-namespace")
    for _ in range(12):
        _execution(tool, second)

    response = _get("executions/", {"source": "square", "tool_uid": tool.uid})
    assert response.status_code == 200, response.data
    assert response.data["total"] == 1
    assert [str(row["execution_id"]) for row in response.data["results"]] == [str(allowed.uid)]

    visible.clear()
    assert _get("executions/", {"source": "square"}).data["total"] == 0
    assert _get(f"executions/{allowed.uid}/").status_code == 404


@pytest.mark.django_db
def test_explicit_blank_scope_only_selects_unscoped_debug_records(history_scope):
    tool, first, _, _ = history_scope
    _execution(tool, first, source="debug")
    unscoped = _execution(tool, first, source="debug", tool_uid="", scope_type="", scope_id="")
    _execution(tool, first)

    response = _get("executions/", {"source": "debug", "scope_type": ""})
    assert response.status_code == 200, response.data
    assert response.data["total"] == 1
    assert [str(row["execution_id"]) for row in response.data["results"]] == [str(unscoped.uid)]
    assert _get("executions/", {"source": "debug"}).data["total"] == 2


@pytest.mark.django_db
@pytest.mark.parametrize("scope_type", ["cross_scene", "cross_system"])
@pytest.mark.parametrize(
    "scope_query", [pytest.param({}, id="omitted-id"), pytest.param({"scope_id": "redundant"}, id="redundant-id")]
)
def test_execution_list_finds_cross_scope_history_with_or_without_scope_id(history_scope, scope_type, scope_query):
    tool, first, _, _ = history_scope
    cross_history = {
        kind: _execution(tool, first, source="debug", scope_type=kind, scope_id="")
        for kind in ("cross_scene", "cross_system")
    }
    _execution(tool, first, source="debug")

    response = _get("executions/", {"source": "debug", "scope_type": scope_type, **scope_query})

    assert response.status_code == 200, response.data
    assert response.data["total"] == 1
    assert [str(row["execution_id"]) for row in response.data["results"]] == [str(cross_history[scope_type].uid)]
    assert response.data["results"][0]["scope_id"] == ""


@pytest.mark.django_db
def test_execution_list_fetches_and_formats_only_the_requested_page(history_scope):
    tool, first, _, _ = history_scope
    created_at = timezone.now()
    records = [_execution(tool, first, created_at=created_at) for _ in range(5)]
    expected = [records[2].uid, records[1].uid]

    with (
        CaptureQueriesContext(connection) as queries,
        patch.object(execution_history, "execution_summary", wraps=execution_history.execution_summary) as summarize,
    ):
        response = _get("executions/", {"page": 2, "page_size": 2})

    assert response.status_code == 200, response.data
    assert {key: response.data[key] for key in ("page", "num_pages", "total")} == {
        "page": 2,
        "num_pages": 3,
        "total": 5,
    }
    assert [str(row["execution_id"]) for row in response.data["results"]] == [str(uid) for uid in expected]
    assert [call.args[0].uid for call in summarize.call_args_list] == expected
    fetches = [
        query["sql"]
        for query in queries
        if ToolExecution._meta.db_table in query["sql"] and "input_data" in query["sql"]
    ]
    assert len(fetches) == 1
    assert "LIMIT 2 OFFSET 2" in fetches[0]


@pytest.mark.django_db
def test_execution_detail_uses_record_owner_namespace_and_public_fields(history_scope):
    tool, first, _, _ = history_scope
    started = timezone.now() - timedelta(minutes=10)
    record = _execution(
        tool,
        first,
        created_at=started,
        finished_at=started + timedelta(seconds=3),
        input_data={
            "summary": [
                {
                    "raw_name": "visible",
                    "display_name": "Visible",
                    "hidden": False,
                    "refillable": True,
                    "value": "sample",
                },
                {
                    "raw_name": "secret",
                    "display_name": "Hidden",
                    "hidden": True,
                    "refillable": True,
                    "value": "secret-sample",
                },
            ],
            "private": "internal-input",
        },
        context_data={"history_visible": False, "poll_snapshot": "not-for-client", "upstream_task_id": "upstream-id"},
        output_data={"items": [{"name": "example"}]},
    )
    foreign = _execution(tool, first, created_by="unrelated-user")
    attachment = ToolExecutionAttachment.objects.create(
        execution=record, storage_key="private-key", filename="report.md", content_type="text/markdown", size_bytes=5
    )

    response = _get(f"executions/{record.uid}/")
    assert response.status_code == 200, response.data
    result = response.data
    assert result["upstream_response"] == {}
    assert result["duration_ms"] == 3000
    assert result["result"] == {"items": [{"name": "example"}]}
    assert result["input_summary"] == [
        {"raw_name": "visible", "display_name": "Visible", "hidden": False, "refillable": True, "value": "sample"},
        {"raw_name": "secret", "display_name": "Hidden", "hidden": True, "refillable": False},
    ]
    assert str(result["attachments"][0]["attachment_id"]) == str(attachment.uid)
    assert not {"input_data", "context_data", "output_data", "id"} & result.keys()
    assert result["attachments"][0]["export_formats"] == ["pdf"]
    assert "storage_key" not in result["attachments"][0]
    assert _get(f"executions/{record.uid}/", namespace="another-namespace").status_code == 404
    assert _get(f"executions/{foreign.uid}/").status_code == 404


@pytest.mark.django_db
def test_attachment_access_rejects_soft_deleted_execution(history_scope):
    tool, first, _, _ = history_scope
    execution = _execution(tool, first)
    attachment = ToolExecutionAttachment.objects.create(
        execution=execution, storage_key="private-key", filename="report.md", content_type="text/markdown", size_bytes=5
    )
    execution.delete()

    with patch("services.web.tool.execution_history.open_attachment") as opener:
        response = _get(f"execution_attachments/{attachment.uid}/")
    assert response.status_code == 404, response.data
    attachment.refresh_from_db()
    assert attachment.execution_id == execution.id
    opener.assert_not_called()


@pytest.mark.parametrize(
    "media, filename, allowed",
    [
        ("text/markdown", "report.md", True),
        ("Text/HTML; charset=utf-8", "report.html", True),
        ("text/plain", "report.txt", True),
        ("application/json", "report.json", True),
        ("image/png", "report.png", True),
        ("image/jpeg", "report.jpg", True),
        ("image/gif", "report.gif", True),
        ("image/webp", "report.webp", True),
        ("text/csv; charset=utf-8", "report.csv", False),
        ("application/pdf", "report.pdf", False),
        ("application/zip", "report.zip", False),
    ],
)
def test_attachment_default_preview_matches_inline_response(media, filename, allowed):
    attachment = SimpleNamespace(uid=uuid4(), filename=filename, content_type=media, size_bytes=4, storage_key="file")
    assert execution_history.attachment_metadata(attachment)["previewable"] is allowed
    with patch.object(execution_history, "open_attachment", return_value=BytesIO(b"data")):
        response = execution_history.attachment_response(attachment, "inline")
    expected = "inline" if allowed else "attachment"
    assert response["Content-Disposition"] == f'{expected}; filename="{filename}"'
    assert response.get("Content-Security-Policy") == ("sandbox" if expected == "inline" else None)
    assert b"".join(response.streaming_content) == b"data"


@pytest.mark.django_db
@pytest.mark.parametrize("types, expected", [(set(), "attachment"), ({"application/pdf"}, "inline")])
def test_preview_override_applies_to_existing_attachment_without_affecting_export(
    history_scope, settings, types, expected
):
    tool, scene, _, _ = history_scope
    record = _execution(tool, scene)
    attachment = ToolExecutionAttachment.objects.create(
        execution=record, filename="report.pdf", content_type="application/pdf", size_bytes=4, storage_key="file"
    )
    settings.API_TOOL_PREVIEW_CONTENT_TYPES = types
    metadata = _get(f"executions/{record.uid}/").data["attachments"][0]
    assert metadata["previewable"] == (expected == "inline")
    assert metadata["export_formats"] == ["pdf"]
    with patch.object(execution_history, "open_attachment", return_value=BytesIO(b"data")):
        response = _get(f"execution_attachments/{attachment.uid}/", {"disposition": "inline"})
    assert response["Content-Disposition"] == f'{expected}; filename="report.pdf"'
    assert response.get("Content-Security-Policy") == ("sandbox" if expected == "inline" else None)
    assert b"".join(response.streaming_content) == b"data"


def test_attachment_stream_closes_on_response_close_even_before_first_chunk():
    from services.web.tool.executions import attachment_response

    body = BytesIO(b"report")
    attachment = SimpleNamespace(
        filename="report.html", content_type="text/html", size_bytes=6, storage_key="internal-blob-key"
    )
    with patch("services.web.tool.execution_history.open_attachment", return_value=body):
        response = attachment_response(attachment, "inline")

    assert response["Content-Disposition"] == 'inline; filename="report.html"'
    assert response["Content-Security-Policy"] == "sandbox"
    assert response["X-Content-Type-Options"] == "nosniff"
    assert not body.closed
    with patch("django.http.response.signals.request_finished.send"):
        response.close()
    assert body.closed


@pytest.fixture
def attachment_repository():
    requests = []
    objects = {}

    class Repository(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):
            pass

        def _response(self, payload, declared_size):
            self.send_response(200)
            if declared_size is None:
                self.send_header("Transfer-Encoding", "chunked")
            else:
                self.send_header("Content-Length", str(declared_size))
            self.send_header("Connection", "close")
            self.end_headers()
            if declared_size is None:
                # A complete first chunk without the final zero-length chunk is a transport error.
                payload = f"{len(payload):x}\r\n".encode() + payload + b"\r\n"
            self.wfile.write(payload)
            self.close_connection = True

        def do_PUT(self):
            requests.append(("PUT", self.path))
            payload = self.rfile.read(int(self.headers["Content-Length"]))
            objects[self.path] = (payload, len(payload))
            receipt = b'{"code":0}'
            self._response(receipt, len(receipt))

        def do_GET(self):
            requests.append(("GET", self.path))
            if self.path == "/repository/api/repo/info/diagnostic/private/GENERIC":
                receipt = b'{"code":0,"data":{"public":false}}'
                self._response(receipt, len(receipt))
                return
            self._response(*objects.get(self.path, (b"", 0)))

    with ThreadingHTTPServer(("127.0.0.1", 0), Repository) as server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        thread.start()
        storage = BKRepoStorage(
            root_path="diagnostic-root",
            username="synthetic-user",
            password="synthetic-only",
            project_id="diagnostic",
            bucket="private",
            endpoint_url=f"http://127.0.0.1:{server.server_port}/bk-repository",
        )
        session = storage.client.get_client()
        session.trust_env = False
        try:
            with patch.object(attachments, "LogExportStorage", return_value=storage):
                assert attachments.private_attachment_storage() is storage
                requests.clear()
                yield storage, objects, requests
        finally:
            session.close()
            server.shutdown()
            thread.join(timeout=2)


@pytest.mark.parametrize("size", [628, 0, TEST_SPOOL_MEMORY + 17])
def test_attachment_download_uses_sdk_root_path(attachment_repository, caplog, size):
    storage, objects, requests = attachment_repository
    payload = b"x" * size
    uid = uuid4()
    key = attachments.attachment_key("execution", uid, storage=storage)
    path = f"/generic/diagnostic/private/{key}"
    with SpooledTemporaryFile(max_size=TEST_SPOOL_MEMORY, mode="w+b") as spool:
        spool.write(payload)
        with caplog.at_level(logging.INFO, logger="bkstorages.backends.bkrepo"):
            attachments.write_attachment(key, spool, storage=storage)
    assert requests == [("PUT", path)]
    assert objects[path][1] == size
    assert objects[path][0] == payload
    assert not any("Authorization:" in entry.message for entry in caplog.records)
    fixture = SimpleNamespace(storage_key=key, size_bytes=size, filename="report.png", content_type="image/png")

    with patch("services.web.tool.executions.ToolExecutionAccess.get_attachment", return_value=fixture):
        response = _get(f"execution_attachments/{uid}/", {"disposition": "inline"})
    try:
        assert response.status_code == 200
        assert response["Content-Type"] == "image/png"
        assert response["Content-Disposition"] == 'inline; filename="report.png"'
        assert response["Content-Length"] == str(size)
        if size > TEST_SPOOL_MEMORY:
            assert response.file_to_stream.file._rolled
        assert b"".join(response.streaming_content) == payload
        assert requests == [("PUT", path), ("GET", path)]
    finally:
        with patch("django.http.response.signals.request_finished.send"):
            response.close()


@pytest.mark.parametrize(
    ("payload", "declared_size", "message"),
    [
        pytest.param(b"", 0, "工具附件传输不完整", id="empty-object"),
        pytest.param(b"", 628, "工具附件传输不完整", id="empty-body"),
        pytest.param(b"short body", 628, "工具附件传输不完整", id="short-body"),
        pytest.param(b"x" * 629, 629, "工具附件大小与执行记录不一致", id="oversized-object"),
        pytest.param(b"partial chunk", None, "读取工具附件失败", id="interrupted-transfer"),
    ],
)
def test_attachment_download_rejects_incomplete_or_oversized_body(
    attachment_repository, payload, declared_size, message
):
    storage, objects, requests = attachment_repository
    uid = uuid4()
    key = attachments.attachment_key("execution", uid, storage=storage)
    path = f"/generic/diagnostic/private/{key}"
    objects[path] = (payload, declared_size)
    fixture = SimpleNamespace(storage_key=key, size_bytes=628, filename="report.png", content_type="image/png")

    with patch("services.web.tool.executions.ToolExecutionAccess.get_attachment", return_value=fixture):
        response = _get(f"execution_attachments/{uid}/")
    try:
        assert response.status_code >= 500
        assert not response.streaming
        assert response.data["message"] == message
        assert requests == [("GET", path)]
    finally:
        with patch("django.http.response.signals.request_finished.send"):
            response.close()


@pytest.mark.django_db
def test_history_rechecks_latest_visibility_and_does_not_expose_failed_files(history_scope):
    tool, scene, _, _ = history_scope
    fields = [
        {"raw_name": "now_hidden", "display_name": "Hidden", "hidden": False, "refillable": True, "value": "secret"},
        {"raw_name": "removed", "display_name": "Removed", "hidden": False, "refillable": True, "value": "old"},
    ]
    record = _execution(tool, scene, status="failed", input_data={"summary": fields})
    attachment = ToolExecutionAttachment.objects.create(
        execution=record, storage_key="private-key", filename="report.md", content_type="text/markdown", size_bytes=5
    )
    Tool.objects.create(
        uid=tool.uid,
        namespace=tool.namespace,
        name=tool.name,
        version=2,
        tool_type="api",
        config={"input_variable": [{"raw_name": "now_hidden", "is_show": False}]},
    )

    detail = _get(f"executions/{record.uid}/").data
    page = _get("executions/").data
    for summary in (detail["input_summary"], page["results"][0]["input_summary"]):
        assert summary == [
            {"raw_name": "now_hidden", "display_name": "Hidden", "hidden": True, "refillable": False},
            {"raw_name": "removed", "display_name": "Removed", "hidden": False, "refillable": False, "value": "old"},
        ]
    assert detail["attachments"] == []
    with patch("services.web.tool.execution_history.open_attachment") as opener:
        assert _get(f"execution_attachments/{attachment.uid}/").status_code == 404
    opener.assert_not_called()


@pytest.mark.django_db
def test_history_filters_many_distinct_tools_with_bounded_queries(history_scope):
    tool, scene, _, _ = history_scope
    _execution(tool, scene)
    for index in range(18):
        current = Tool.objects.create(namespace=NAMESPACE, name=f"Tool {index}", version=1, tool_type="api")
        ResourceBinding.objects.create(
            resource_type=ResourceVisibilityType.TOOL,
            resource_id=current.uid,
            binding_type=BindingType.PLATFORM_BINDING,
            visibility_type=VisibilityScope.ALL_SCENES,
        )
        _execution(current, scene)

    with CaptureQueriesContext(connection) as queries:
        response = _get("executions/", {"page_size": 2})
    assert response.data["total"] == 19
    assert len(response.data["results"]) == 2
    assert len(queries) <= 14


@pytest.mark.django_db
def test_system_history_uses_only_current_backend_manager_roles(history_scope, settings):
    tool, scene, _, _ = history_scope
    ResourceBinding.objects.filter(resource_id=tool.uid).update(visibility_type=VisibilityScope.ALL_SYSTEMS)
    system_id = "history-system"
    record = _execution(tool, scene, scope_type="system", scope_id=system_id)
    attachment = ToolExecutionAttachment.objects.create(
        execution=record, storage_key="private-key", filename="report.md", content_type="text/markdown", size_bytes=5
    )
    SystemRole.objects.create(system_id=system_id, username=OPERATOR, role=IAM_MANAGER_ROLE)

    # V3 的角色同步可以先于系统入库，切换到 V4 后历史角色仅供回切。
    settings.IAM_PERMISSION_BACKEND = "v3"
    assert _get("executions/").data["total"] == 1
    assert _get(f"executions/{record.uid}/").status_code == 200

    system = System.objects.create(system_id=system_id, namespace=NAMESPACE, managers=[])
    settings.IAM_PERMISSION_BACKEND = "v4"
    assert _get("executions/").data["total"] == 0
    assert _get(f"executions/{record.uid}/").status_code == 404
    assert _get(f"execution_attachments/{attachment.uid}/").status_code == 404

    system.managers = [OPERATOR]
    system.save(update_fields=["managers"])
    assert _get(f"executions/{record.uid}/").status_code == 200


@pytest.mark.django_db
def test_v4_batch_history_matches_detail_under_distinct_manage_and_view_actions(history_scope, settings):
    from apps.permission.handlers.service import PermissionService

    tool, first, second, _ = history_scope
    scene_tool = Tool.objects.create(namespace=NAMESPACE, name="Scene-owned", version=1, tool_type="api")
    binding = ResourceBinding.objects.create(
        resource_type=ResourceVisibilityType.TOOL, resource_id=scene_tool.uid, binding_type=BindingType.SCENE_BINDING
    )
    ResourceBindingScene.objects.create(binding=binding, scene=second)
    cases = {
        _execution(tool, first): True,
        _execution(tool, second): False,
        _execution(tool, first, source="debug"): False,
        _execution(tool, first, source="debug", tool_uid=""): False,
        _execution(tool, second, source="debug", tool_uid=""): True,
        _execution(scene_tool, second, source="debug"): True,
    }
    settings.IAM_PERMISSION_BACKEND = "v4"
    authorized = {ActionEnum.VIEW_SCENE.id: str(first.scene_id), ActionEnum.MANAGE_SCENE.id: str(second.scene_id)}

    def allowed(action, resource):
        return resource is not None and authorized.get(action) == resource["id"]

    with (
        patch("services.web.common.scope_permission.Permission", PermissionService),
        patch("apps.permission.handlers.iam_v4.IAMV4Permission.has_action_any_permission", return_value=False),
        patch("apps.permission.handlers.iam_v4.api.bk_iam_v4.direct_auth") as direct,
        patch("apps.permission.handlers.iam_v4.api.bk_iam_v4.direct_auth_by_resources") as batch,
    ):
        direct.request.side_effect = lambda payload: {"allowed": allowed(payload["action_id"], payload.get("resource"))}
        batch.side_effect = lambda **payload: [
            {"resource_id": item["id"], "allowed": allowed(payload["action_id"], item)} for item in payload["resources"]
        ]
        response = _get("executions/")
        assert response.status_code == 200
        assert {str(row["execution_id"]) for row in response.data["results"]} == {
            str(record.uid) for record, visible in cases.items() if visible
        }
        assert {call.kwargs["action_id"] for call in batch.call_args_list} == {
            ActionEnum.VIEW_SCENE.id,
            ActionEnum.MANAGE_SCENE.id,
        }
        for record, visible in cases.items():
            assert _get(f"executions/{record.uid}/").status_code == (200 if visible else 404)


@pytest.mark.django_db
def test_history_sorts_before_pagination_with_running_and_tied_records(history_scope):
    tool, scene, _, _ = history_scope
    now = timezone.now()
    records = [_execution(tool, scene) for _ in range(3)]
    for record, age, duration in zip(records, (60, 40, 20), (5, 5, None)):
        start = now - timedelta(seconds=age)
        ToolExecution.objects.filter(pk=record.pk).update(
            created_at=start,
            finished_at=start + timedelta(seconds=duration) if duration else None,
            status="succeeded" if duration else "processing",
        )

    def ids(**query):
        response = _get("executions/", query)
        assert response.status_code == 200, response.data
        return [str(row["execution_id"]) for row in response.data["results"]]

    first, second, running = [str(record.uid) for record in records]
    assert ids() == [running, second, first]
    assert ids(sort="submitted_at") == [first, second, running]
    assert ids(sort="-duration_ms,submitted_at") == [running, first, second]
    assert ids(sort="duration_ms", page_size=1, page=2) == [first]
    assert _get("executions/", {"sort": "input_data"}).status_code == 400


@pytest.mark.django_db
@pytest.mark.parametrize(
    "media,filename,source",
    [
        ("text/markdown; charset=UTF-8", "report.md", b"# Report"),
        ("text/html", "report.html", b"<h1>Report</h1>"),
        ("application/pdf", "report.pdf", b"%PDF-1.4 test"),
    ],
)
def test_authorized_attachment_pdf_download(history_scope, attachment_repository, media, filename, source):
    tool, scene, _, _ = history_scope
    _, objects, requests = attachment_repository
    objects["/generic/diagnostic/private/report"] = (source, len(source))
    attachment = ToolExecutionAttachment.objects.create(
        execution=_execution(tool, scene),
        filename=filename,
        content_type=media,
        storage_key="report",
        size_bytes=len(source),
    )
    url = f"execution_attachments/{attachment.uid}/"
    response = _get(url, {"export_format": "pdf", "disposition": "inline"})
    assert response.status_code == 200
    assert response["Content-Type"] == "application/pdf"
    assert "Content-Security-Policy" not in response
    assert response["Content-Disposition"].startswith("attachment;")
    assert ".pdf" in response["Content-Disposition"]
    assert response["Cache-Control"] == "private, no-store"
    body = b"".join(response.streaming_content)
    assert body.startswith(b"%PDF-")
    if media == "application/pdf":
        assert body == source
    assert requests == [("GET", "/generic/diagnostic/private/report")]
    with patch("django.http.response.signals.request_finished.send"):
        response.close()


@pytest.mark.django_db
def test_pdf_checks_owner_format_and_size_before_storage(history_scope, settings):
    tool, scene, _, _ = history_scope
    settings.API_TOOL_PDF_MAX_SOURCE_BYTES = 8
    with patch("services.web.tool.execution_history.open_attachment") as opener:
        for owner, media, size, code in [
            ("other", "text/markdown", 4, 404),
            (OPERATOR, "text/csv", 4, 400),
            (OPERATOR, "text/html", 9, 400),
        ]:
            attachment = ToolExecutionAttachment.objects.create(
                execution=_execution(tool, scene, created_by=owner),
                filename="report.md",
                content_type=media,
                size_bytes=size,
                storage_key="key",
            )
            if owner == OPERATOR:
                assert execution_history.attachment_metadata(attachment)["export_formats"] == []
            response = _get(f"execution_attachments/{attachment.uid}/", {"export_format": "pdf"})
            assert response.status_code == code
        opener.assert_not_called()


@pytest.mark.django_db
def test_export_failure_never_returns_html(history_scope):
    tool, scene, _, _ = history_scope
    body = BytesIO(b"<b>private</b>")
    attachment = ToolExecutionAttachment.objects.create(
        execution=_execution(tool, scene),
        filename="report.html",
        content_type="text/html",
        size_bytes=14,
        storage_key="report",
    )
    with patch("services.web.tool.execution_history.open_attachment", return_value=body), patch.object(
        ReportDocumentExporter, "_create_pdf", side_effect=ReportExportError("private")
    ):
        response = _get(f"execution_attachments/{attachment.uid}/", {"export_format": "pdf"})
    assert body.closed
    assert response.status_code >= 500
    assert "private" not in str(response.data)


@pytest.mark.django_db
def test_history_summaries_do_not_load_deferred_fields_per_row(history_scope, django_assert_num_queries):
    tool, scene, _, _ = history_scope
    for _ in range(3):
        _execution(tool, scene, status="failed", message="任务未找到")
    access = execution_history.ToolExecutionAccess(NAMESPACE, OPERATOR)
    records = list(access.list_queryset({"tool_uid": str(tool.uid)}))
    assert len(records) == 3
    with django_assert_num_queries(0):
        for record in records:
            assert execution_history.execution_summary(record, timezone.now(), tool=tool)["message"] == "任务未找到"


@pytest.mark.django_db
@pytest.mark.parametrize("detail", [False, True], ids=["list", "detail"])
def test_execution_history_accepts_blank_display_names(history_scope, detail):
    tool, scene, _, _ = history_scope
    summary = [
        {"raw_name": "visible", "display_name": "", "hidden": False, "refillable": True, "value": "alice"},
        {"raw_name": "secret", "display_name": "", "hidden": True, "refillable": False},
    ]
    record = _execution(tool, scene, input_data={"summary": summary})

    response = _get(f"executions/{record.uid}/") if detail else _get("executions/", {"tool_uid": str(tool.uid)})
    assert response.status_code == 200, response.data
    result = response.data if detail else response.data["results"][0]
    assert result["input_summary"] == summary


@pytest.mark.django_db
def test_failed_execution_lists_the_same_message_as_detail(history_scope):
    tool, scene, _, _ = history_scope
    record = _execution(tool, scene, status="failed", execution_mode="async", message="任务未找到")
    listing = _get("executions/", {"tool_uid": str(tool.uid)})
    detail = _get(f"executions/{record.uid}/")
    assert listing.data["results"][0]["message"] == detail.data["message"] == record.message


@pytest.mark.django_db
def test_failed_detail_only_returns_public_exchange_fields(history_scope):
    tool, scene, _, _ = history_scope
    response = {"http_status": 400, "response": {"error": {"details": [{"field": "start_time"}]}}}
    record = _execution(
        tool,
        scene,
        status="failed",
        context_data={
            "submit": {"http_status": 202, "request": {"json": {"private": True}}},
            "poll": {**response, "error_type": "InternalError", "request": {"method": "get"}},
            "poll_snapshot": "encrypted",
            "poll_dispatch": {"token": "private"},
        },
    )
    detail = _get(f"executions/{record.uid}/").data
    assert detail["upstream_response"] == {"submit": {"http_status": 202}, "poll": response}
    assert "upstream_response" not in _get("executions/").data["results"][0]
