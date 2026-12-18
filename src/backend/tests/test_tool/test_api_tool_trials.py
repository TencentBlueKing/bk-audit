# -*- coding: utf-8 -*-
import json
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import pytest
from django.urls import resolve
from rest_framework.exceptions import PermissionDenied
from rest_framework.test import APIRequestFactory, force_authenticate

from core.exceptions import ValidationError
from core.utils.renderers import APIRenderer
from services.web.scene.models import Scene
from services.web.tool import resources
from services.web.tool.models import Tool, ToolExecution
from tests.test_tool.test_api_tool_files import NAMESPACE, USER, UpstreamResponse
from tests.test_tool.test_api_tool_files import file_tool as _file_tool

file_tool = _file_tool


def _debug(config, stage, *, context=None, **params):
    return resources.ToolExecuteDebug().request(
        {
            "namespace": NAMESPACE,
            "tool_type": "api",
            "config": config,
            "params": {
                "debug_stage": stage,
                "tool_variables": [{"raw_name": "condition", "value": "example"}],
                **params,
            },
            **(context or {}),
        }
    )


@pytest.mark.django_db
def test_full_debug_reports_storage_failure_after_upstream_success(file_tool):
    tool, _ = file_tool
    upstream = UpstreamResponse("text/markdown", b"# Report", disposition='attachment; filename="report.md"')
    with (
        patch("services.web.tool.executor.tool.requests.request", return_value=upstream),
        patch("services.web.tool.attachments.write_attachment", side_effect=OSError("private storage details")),
        patch("services.web.tool.attachments.delete_attachment"),
    ):
        result = _debug(deepcopy(tool.config), "full")
    data = result["data"]
    record = ToolExecution.objects.get(uid=data["execution_id"])
    assert record.status == "failed"
    assert data["status_code"] == 200 and data["err_type"] == "request_error"
    assert data["attachments"] == [] and data["result"] is None
    assert APIRenderer._extract_tool_execute_message(result) == data["message"] == record.message == "文件转存失败"


@pytest.mark.django_db
def test_first_full_debug_discovers_and_saves_a_file_without_result_kind(file_tool):
    tool, _ = file_tool
    config = deepcopy(tool.config)
    assert "result_schema" not in config["output_config"]
    upstream = UpstreamResponse("text/markdown", b"# Report", disposition='attachment; filename="report.md"')
    with (
        patch("services.web.tool.executor.tool.requests.request", return_value=upstream),
        patch("services.web.tool.attachments.write_attachment"),
    ):
        result = _debug(config, "full")
    data = result["data"]
    assert result["tool_type"] == "api"
    record = ToolExecution.objects.get(uid=data["execution_id"], created_by=USER)
    assert record.source == "debug" and record.status == "succeeded"
    assert record.tool_uid == "" and record.scope_type == ""
    assert [row["filename"] for row in data["attachments"]] == ["report.md"]

    config["output_config"].update({"result_schema": {"kind": "files"}, "last_debug_execution_id": str(record.uid)})
    saved = resources.CreatePlatformSceneTool().request(
        {"namespace": NAMESPACE, "name": "Adopt debug sample", "tool_type": "api", "config": config}
    )
    record.refresh_from_db()
    assert str(record.tool_uid) == str(saved["uid"])
    assert Tool.last_version_tool(saved["uid"]).config["output_config"]["last_debug_execution_id"] == str(record.uid)


@pytest.mark.django_db
def test_platform_debug_and_save_ignore_page_scope(file_tool):
    template, scene = file_tool
    config = deepcopy(template.config)
    page = {"scope_type": "scene", "scope_id": str(scene.scene_id)}
    other = Scene.objects.create(name="Final visibility")
    with patch(
        "services.web.tool.executor.tool.requests.request", return_value=UpstreamResponse("application/json", b'{}')
    ):
        sample_id = _debug(config, "full", context=page)["data"]["execution_id"]
    config["output_config"].update(
        last_debug_execution_id=str(sample_id), enable_grouping=True, groups=[{"name": "Test"}]
    )
    saved = resources.CreatePlatformSceneTool().request(
        {
            "namespace": NAMESPACE,
            "tool_type": "api",
            "name": "Platform sample",
            "config": config,
            "visibility": {"visibility_type": "specific_scenes", "scene_ids": [other.scene_id]},
            "scope_type": "system",
        }
    )
    record = ToolExecution.objects.get(uid=sample_id)
    assert (record.scope_type, record.scope_id, record.tool_uid) == ("", "", str(saved["uid"]))
    with patch(
        "services.web.tool.executor.tool.requests.request", return_value=UpstreamResponse("application/json", b'{}')
    ):
        second = _debug(config, "full", context={**page, "uid": saved["uid"]})["data"]["execution_id"]
    config["output_config"]["last_debug_execution_id"] = str(second)
    resources.UpdatePlatformSceneTool().request({"namespace": NAMESPACE, "uid": saved["uid"], "config": config, **page})
    assert ToolExecution.objects.get(uid=second).scope_type == ""


@pytest.mark.django_db
def test_scene_sample_only_adopted_in_own_scene(file_tool):
    template, scene = file_tool
    config = deepcopy(template.config)
    with patch(
        "services.web.tool.executor.tool.requests.request", return_value=UpstreamResponse("application/json", b'{}')
    ):
        sample_id = _debug(config, "full", context={"scene_id": scene.scene_id})["data"]["execution_id"]
    config["output_config"]["last_debug_execution_id"] = str(sample_id)
    payload = {"namespace": NAMESPACE, "tool_type": "api", "name": "Scene sample", "config": config}
    other = Scene.objects.create(name="Other")
    with pytest.raises(ValidationError, match="范围"):
        resources.CreateSceneScopeTool().request({**payload, "scene_id": other.scene_id})
    with pytest.raises(ValidationError, match="范围"):
        resources.CreatePlatformSceneTool().request(payload)
    saved = resources.CreateSceneScopeTool().request({**payload, "scene_id": scene.scene_id})
    with patch("services.web.tool.executor.tool.requests.request") as upstream:
        for context in ({}, {"scene_id": other.scene_id}):
            with pytest.raises(PermissionDenied):
                _debug(config, "full", context={**context, "uid": saved["uid"]})
        upstream.assert_not_called()
    with patch(
        "services.web.tool.executor.tool.requests.request", return_value=UpstreamResponse("application/json", b'{}')
    ):
        second = _debug(config, "full", context={"uid": saved["uid"], "scene_id": scene.scene_id})["data"][
            "execution_id"
        ]
    assert ToolExecution.objects.get(uid=second).scope_id == str(scene.scene_id)
    config["output_config"]["last_debug_execution_id"] = str(second)
    resources.UpdateSceneScopeTool().request(
        {"namespace": NAMESPACE, "uid": saved["uid"], "scene_id": scene.scene_id, "config": config}
    )


@pytest.mark.django_db
def test_platform_save_rejects_a_scoped_sample_from_another_namespace(file_tool):
    tool, scene = file_tool
    scope = {"scope_type": "scene", "scope_id": str(scene.scene_id)}
    config = deepcopy(tool.config)
    upstream = UpstreamResponse("application/json", b'{"count": 7}')
    with patch("services.web.tool.executor.tool.requests.request", return_value=upstream):
        sample_id = _debug(config, "full", context=scope)["data"]["execution_id"]
    config["output_config"]["last_debug_execution_id"] = str(sample_id)
    with pytest.raises(ValidationError, match="调试样例不可用于当前工具或范围"):
        resources.CreatePlatformSceneTool().request(
            {
                "namespace": "other-namespace",
                "tool_type": "api",
                "name": "Debug sample from another namespace",
                "config": config,
                **scope,
            }
        )
    record = ToolExecution.objects.get(uid=sample_id)
    assert record.tool_uid == ""
    assert not Tool.objects.filter(name="Debug sample from another namespace").exists()


@pytest.mark.django_db
def test_platform_edit_matches_new_sample_to_the_saved_namespace(file_tool):
    tool, scene = file_tool
    config = deepcopy(tool.config)
    saved = resources.CreatePlatformSceneTool().request(
        {"namespace": NAMESPACE, "tool_type": "api", "name": "Editable namespace", "config": config}
    )
    scope = {"scope_type": "scene", "scope_id": str(scene.scene_id)}
    upstream = UpstreamResponse("application/json", b'{"count": 7}')
    with patch("services.web.tool.executor.tool.requests.request", return_value=upstream):
        sample_id = _debug(config, "full", context={**scope, "uid": saved["uid"]})["data"]["execution_id"]
    config["output_config"]["last_debug_execution_id"] = str(sample_id)
    update = {"uid": saved["uid"], "namespace": "other-namespace"}

    with pytest.raises(ValidationError, match="调试样例不可用于当前工具或范围"):
        resources.UpdatePlatformSceneTool().request({**update, "config": config, **scope})
    assert Tool.last_version_tool(saved["uid"]).namespace == NAMESPACE

    resources.UpdatePlatformSceneTool().request(update)
    assert Tool.last_version_tool(saved["uid"]).namespace == "other-namespace"


@pytest.mark.django_db
def test_scene_debug_rejects_inactive_scene(file_tool):
    tool, scene = file_tool
    scene.status = "disabled"
    scene.save(update_fields=["status"])
    with patch("services.web.tool.executor.tool.requests.request") as upstream:
        for target in ({}, {"uid": tool.uid}):
            with pytest.raises(PermissionDenied):
                _debug(tool.config, "full", context={"scene_id": scene.scene_id, **target})
    upstream.assert_not_called()


@pytest.mark.django_db
def test_full_async_debug_immediate_failure_returns_the_stored_sanitized_message(file_tool):
    template, _ = file_tool
    config = deepcopy(template.config)
    config["api_config"]["headers"] = [{"key": "Authorization", "value": "fixture-auth-credential"}]
    config["output_config"].update(
        response_mode="async",
        polling={
            "task_id_path": "id",
            "timeout_minutes": 5,
            "poll_request": {
                "url": "https://files.example.invalid/status",
                "method": "GET",
                "parameters": [{"position": "query", "name": "id", "source": "task_id"}],
            },
            "poll_response": {"status_path": "status", "success_values": ["done"]},
        },
    )
    upstream = UpstreamResponse("application/json", b'{"error": {"message": "Denied fixture-auth-credential"}}')
    upstream.status_code = 403

    with patch("services.web.tool.executor.tool.requests.request", return_value=upstream):
        data = _debug(config, "full")["data"]

    record = ToolExecution.objects.get(uid=data["execution_id"])
    assert data["status"] == record.status == "failed"
    assert data["message"] == record.message == "Denied ***"


@pytest.mark.django_db
@pytest.mark.parametrize("legacy", [False, True])
def test_editing_display_purpose_preserves_an_adopted_sample_for_another_editor(file_tool, legacy):
    tool, scene = file_tool
    config = deepcopy(tool.config)
    upstream = UpstreamResponse("application/json", b'{"count": 7}')
    with patch("services.web.tool.executor.tool.requests.request", return_value=upstream):
        record_id = _debug(config, "full")["data"]["execution_id"]
    config["output_config"]["last_debug_execution_id"] = str(record_id)
    saved = resources.CreatePlatformSceneTool().request(
        {
            "namespace": NAMESPACE,
            "name": "Change presentation of an adopted sample",
            "tool_type": "api",
            "visibility": {"visibility_type": "specific_scenes", "scene_ids": [scene.scene_id]},
            "config": config,
        }
    )
    uid = saved["uid"]
    stored = Tool.last_version_tool(uid)
    original_version = stored.version
    if legacy:
        stored.config.pop("default_value_overrides")
        for field in (
            "display_purpose",
            "response_mode",
            "groups",
            "enable_pagination",
            "pagination_config",
            "polling",
        ):
            stored.config["output_config"].pop(field, None)
        stored.config["output_config"]["display_purpose"] = "query"
        stored.save(update_fields=["config"])

    path = f"/api/v1/namespaces/{NAMESPACE}/tool/platform/{uid}/"
    route = resolve(path)
    editor = SimpleNamespace(username="another-editor", is_authenticated=True)

    def edit(config, **metadata):
        request = APIRequestFactory().put(path, {"config": config, **metadata}, format="json")
        force_authenticate(request, user=editor)
        return route.func(request, **route.kwargs)

    updated = deepcopy(stored.config)
    with (
        patch("services.web.tool.resources.get_request_username", return_value=editor.username),
        patch("apps.permission.handlers.service.PermissionService.is_allowed", return_value=True),
    ):
        response = edit(updated, display_purpose="analysis", description="Renamed metadata")
        assert response.status_code == 200, response.data
        assert response.data["version"] == original_version

        sample_change = deepcopy(updated)
        sample_change["output_config"]["last_debug_execution_id"] = str(uuid4())
        rejected = edit(sample_change)
        assert rejected.status_code == 400, rejected.data
        assert "调试样例不可用于当前工具或范围" in rejected.data["message"]

        source_change = deepcopy(updated)
        source_change["input_variable"][0].update(
            field_category="dynamic_select", data_source={"uid": str(uuid4()), "param_bindings": {}}
        )
        rejected = edit(source_change)
        assert rejected.status_code == 404, rejected.data

    current = Tool.last_version_tool(uid)
    assert current.display_purpose == "analysis"
    assert current.description == "Renamed metadata"
    assert current.config == stored.config
    assert current.config["output_config"]["last_debug_execution_id"] == str(record_id)
    updated["output_config"].update(enable_grouping=True, groups=[{"name": "New group"}])
    with patch("services.web.tool.resources.get_request_username", return_value=editor.username):
        changed = resources.UpdatePlatformSceneTool().request({"uid": uid, "namespace": NAMESPACE, "config": updated})
    assert changed["version"] == original_version + 1
    assert Tool.last_version_tool(uid).config["output_config"]["last_debug_execution_id"] == str(record_id)


@pytest.mark.django_db
@pytest.mark.parametrize("stage", ["submit", "poll"])
def test_single_step_trial_does_not_create_execution_or_publish_a_file(file_tool, stage):
    tool, _ = file_tool
    config = deepcopy(tool.config)
    if stage == "submit":
        config.pop("output_config")
        params = {}
    else:
        config["output_config"] = {
            "polling": {
                "poll_request": {
                    "url": "https://files.example.invalid/status/{task_id}",
                    "method": "GET",
                    "parameters": [{"name": "task_id", "position": "path", "source": "task_id"}],
                }
            }
        }
        params = {"poll_params": [{"position": "path", "name": "task_id", "value": "fixture-id"}]}
    response = UpstreamResponse("application/pdf", b"%PDF-example")
    with (
        patch("services.web.tool.executor.tool.requests.request", return_value=response) as upstream,
        patch("services.web.tool.attachments.private_attachment_storage") as storage,
    ):
        data = _debug(config, stage, **params)["data"]

    assert data["debug_stage"] == stage
    assert len(data["attachments"]) == 1
    assert "attachment_id" not in data["attachments"][0]
    assert not ToolExecution.objects.filter(namespace=NAMESPACE).exists()
    storage.assert_not_called()
    upstream.assert_called_once()


@pytest.mark.django_db
def test_save_tool_rejects_other_users_debug_sample(file_tool):
    tool, _ = file_tool
    record = ToolExecution.objects.create(
        namespace=NAMESPACE,
        created_by="another-user",
        scope_type="scene",
        scope_id="5",
        source="debug",
        execution_mode="sync",
        status="succeeded",
    )
    config = deepcopy(tool.config)
    config["output_config"]["last_debug_execution_id"] = str(record.uid)
    with pytest.raises(ValidationError, match="调试样例不可用于当前工具或范围"):
        resources.CreatePlatformSceneTool().request(
            {"namespace": NAMESPACE, "name": "Other user's debug record", "tool_type": "api", "config": config}
        )
    record.refresh_from_db()
    assert record.tool_uid == ""
    assert not Tool.objects.filter(name="Other user's debug record").exists()


@pytest.mark.django_db
def test_poll_trial_sends_different_values_for_the_same_name_in_query_and_body(file_tool):
    tool, _ = file_tool
    config = deepcopy(tool.config)
    config["output_config"] = {
        "polling": {
            "poll_request": {
                "url": "https://files.example.invalid/status",
                "method": "POST",
                "parameters": [
                    {"position": "query", "name": "format", "source": "task_id"},
                    {"position": "body", "name": "format", "source": "literal", "value": "unused"},
                ],
            }
        }
    }
    query = {"position": "query", "name": "format", "value": "compact"}
    body = {"position": "body", "name": "format", "value": {"mode": "", "limit": 5}}
    with patch(
        "services.web.tool.executor.tool.requests.request", return_value=UpstreamResponse("application/json", b"{}")
    ) as upstream:
        for invalid in (
            [query],
            [query, body, {**body, "name": "extra"}],
            [query, query, body],
            [query, {**body, "value": None}],
        ):
            serializer = resources.ToolExecuteDebug.RequestSerializer(
                data={"tool_type": "api", "config": config, "params": {"debug_stage": "poll", "poll_params": invalid}}
            )
            assert not serializer.is_valid()
        upstream.assert_not_called()

        assert _debug(config, "poll", poll_params=[query, body])["data"]["result"] == {}

    assert upstream.call_args.kwargs["params"] == {"format": "compact"}
    assert upstream.call_args.kwargs["json"] == {"format": {"mode": "", "limit": 5}}


def _poll_path_config(tool):
    config = deepcopy(tool.config)
    config["output_config"]["polling"] = {
        "poll_request": {
            "url": "https://files.example.invalid/status/{task_id}",
            "method": "GET",
            "parameters": [{"name": "task_id", "position": "path", "source": "task_id"}],
        }
    }
    return config


@pytest.mark.django_db
@pytest.mark.parametrize("value", ["", ".", "..", True, {"a": 1}, [1]])
def test_invalid_trial_path_value_is_a_request_error(file_tool, value):
    tool, _ = file_tool
    path = f"/api/v1/namespaces/{NAMESPACE}/tool/tool_execute_debug/"
    route = resolve(path)
    request = APIRequestFactory().post(
        path,
        {
            "tool_type": "api",
            "config": _poll_path_config(tool),
            "params": {
                "debug_stage": "poll",
                "poll_params": [{"position": "path", "name": "task_id", "value": value}],
            },
        },
        format="json",
    )
    force_authenticate(request, user=SimpleNamespace(username=USER, is_authenticated=True))
    with (
        patch("apps.permission.handlers.service.PermissionService.is_allowed", return_value=True),
        patch("services.web.tool.executor.tool.requests.request") as upstream,
    ):
        response = route.func(request, **route.kwargs)

    assert response.status_code == 400, response.data
    upstream.assert_not_called()


@pytest.mark.django_db
@pytest.mark.parametrize("stage", ["submit", "poll"])
def test_trial_preserves_business_values_and_masks_only_credential_echoes(file_tool, stage):
    tool, _ = file_tool
    config = _poll_path_config(tool)
    config["api_config"]["headers"] = [
        {"key": "X-Api-Key", "value": "fixture-api-key"},
        {"key": "Content-Type", "value": "application/json"},
        {"key": "X-Version", "value": "1"},
    ]
    payload = {
        "token": "token-state",
        "secret_key": "key-state",
        "signature": "signature-state",
        "authorization": "approval-state",
        "report": {"x-api-key": "fixture-api-key", "note": "used fixture-api-key"},
        "content-type": "application/json",
        "x-version": "1",
    }
    args = {"poll_params": [{"position": "path", "name": "task_id", "value": 0}]} if stage == "poll" else {}
    upstream = UpstreamResponse("application/json", json.dumps(payload).encode())
    with patch("services.web.tool.executor.tool.requests.request", return_value=upstream):
        data = _debug(config, stage, **args)["data"]

    assert data["result"] == {**payload, "report": {"x-api-key": "***", "note": "used ***"}}


@pytest.mark.django_db
@pytest.mark.parametrize("mixed", [False, True])
def test_sync_response_and_history_share_the_same_redacted_json(file_tool, mixed):
    from core.sensitive import REDACTED
    from services.web.tool.execution_history import execution_detail
    from tests.test_tool.test_api_tool_files import BOUNDARY, MIXED, _run

    tool, scene = file_tool
    token = "synthetic-credential-for-test"
    tool.config["api_config"]["headers"] = [{"key": "Authorization", "value": f"Bearer {token}"}]
    content = json.dumps({"echo": token, "count": 2}).encode()
    if mixed:
        tool.save(update_fields=["config"])
        response = UpstreamResponse(
            f"multipart/mixed; boundary={BOUNDARY.decode()}", MIXED.replace(b'{"count": 2}', content)
        )
    else:
        response = UpstreamResponse("application/json", content)

    with (
        patch("services.web.tool.executor.tool.requests.request", return_value=response) as upstream,
        patch("services.web.tool.attachments.write_attachment"),
    ):
        data = (_run(tool, scene, True) if mixed else _debug(tool.config, "full"))["data"]
    assert upstream.call_args.kwargs["headers"]["Authorization"] == f"Bearer {token}"
    record = ToolExecution.objects.get(uid=data["execution_id"])
    expected = {"echo": REDACTED, "count": 2}
    assert data["result"] == record.output_data == execution_detail(record)["result"] == expected
    assert len(data["attachments"]) == (2 if mixed else 0)


@pytest.mark.django_db
@pytest.mark.parametrize(
    "stage,status,body,expected",
    [
        ("poll", 404, b"", "轮询接口返回 404，请检查任务 ID 及轮询地址"),
        ("poll", 403, b'{"error":{"message":"denied task-example token=abc"}}', "denied *** token=***"),
        ("submit", 400, b'{"msg":"invalid filter"}', "invalid filter"),
        ("full", 403, b'{"detail":"denied fixture-api-key"}', "denied ***"),
    ],
)
def test_trial_failure_envelope(file_tool, stage, status, body, expected):
    tool, _ = file_tool
    config = _poll_path_config(tool) if stage == "poll" else deepcopy(tool.config)
    config["api_config"]["headers"] = [{"key": "X-Api-Key", "value": "fixture-api-key"}]
    path = f"/api/v1/namespaces/{NAMESPACE}/tool/tool_execute_debug/"
    params = {"debug_stage": stage, "tool_variables": [{"raw_name": "condition", "value": "example"}]}
    if stage == "poll":
        params = {
            "debug_stage": stage,
            "poll_params": [{"position": "path", "name": "task_id", "value": "task-example"}],
        }
    request = APIRequestFactory().post(path, {"tool_type": "api", "config": config, "params": params}, format="json")
    force_authenticate(request, user=SimpleNamespace(username=USER, is_authenticated=True))
    upstream = UpstreamResponse("application/json", body)
    upstream.status_code = status
    route = resolve(path)
    with patch("apps.permission.handlers.service.PermissionService.is_allowed", return_value=True), patch(
        "services.web.tool.executor.tool.requests.request", return_value=upstream
    ):
        response = route.func(request, **route.kwargs)
        response.render()
    assert response.status_code == 200
    envelope = json.loads(response.content)
    assert envelope["result"] is True and envelope["code"] == 0
    assert envelope["message"] == expected
    assert envelope["data"]["data"]["status_code" if stage == "full" else "http_status"] == status
    for secret in (b"fixture-api-key", b"task-example", b"token=abc"):
        assert secret not in response.content
