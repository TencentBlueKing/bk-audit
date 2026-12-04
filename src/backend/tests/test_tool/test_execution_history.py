# -*- coding: utf-8 -*-
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from django.urls import resolve
from django.utils import timezone
from rest_framework.test import APIRequestFactory, force_authenticate

from apps.permission.handlers.actions import ActionEnum
from services.web.scene.constants import (
    BindingType,
    PanelStatus,
    ResourceVisibilityType,
    VisibilityScope,
)
from services.web.scene.models import ResourceBinding, ResourceBindingScene, Scene
from services.web.tool.models import Tool, ToolExecution, ToolExecutionAttachment

NAMESPACE = "execution-history-test"
OPERATOR = "history-test-alice"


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
        patch("services.web.tool.resources.get_request_username", return_value=OPERATOR),
    ):
        first = Scene.objects.create(name="visible execution history")
        second = Scene.objects.create(name="unavailable execution history")
        visible = {str(first.scene_id)}
        permission.return_value.is_allowed.side_effect = lambda action, instances, **options: (
            action in (ActionEnum.VIEW_SCENE, ActionEnum.MANAGE_SCENE) and instances[0].id in visible
        )
        permission.return_value.has_action_any_permission.side_effect = (
            lambda action: action == ActionEnum.MANAGE_PLATFORM
        )
        tool = Tool.objects.create(
            namespace=NAMESPACE, name="Execution history tool", version=1, tool_type="api", status=PanelStatus.PUBLISHED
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
    assert result["duration_ms"] == 3000
    assert result["result"] == {"items": [{"name": "example"}]}
    assert result["input_summary"] == [
        {"raw_name": "visible", "display_name": "Visible", "hidden": False, "refillable": True, "value": "sample"},
        {"raw_name": "secret", "display_name": "Hidden", "hidden": True, "refillable": False},
    ]
    assert str(result["attachments"][0]["attachment_id"]) == str(attachment.uid)
    assert not {"input_data", "context_data", "output_data", "id"} & result.keys()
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

    with patch("services.web.tool.executions.open_attachment") as opener:
        response = _get(f"execution_attachments/{attachment.uid}/")
    assert response.status_code == 404, response.data
    attachment.refresh_from_db()
    assert attachment.execution_id == execution.id
    opener.assert_not_called()


def test_attachment_stream_closes_on_response_close_even_before_first_chunk():
    from services.web.tool.executions import attachment_response

    class Stream:
        closed = False

        def __iter__(self):
            yield b"report"

        def close(self):
            self.closed = True

    body = Stream()
    attachment = SimpleNamespace(
        filename="report.html", content_type="text/html", size_bytes=6, storage_key="internal-blob-key"
    )
    with patch("services.web.tool.executions.open_attachment", return_value=body):
        response = attachment_response(attachment, "inline")

    assert response["Content-Disposition"] == 'inline; filename="report.html"'
    assert response["Content-Security-Policy"] == "sandbox"
    assert response["X-Content-Type-Options"] == "nosniff"
    assert not body.closed
    with patch("django.http.response.signals.request_finished.send"):
        response.close()
    assert body.closed
