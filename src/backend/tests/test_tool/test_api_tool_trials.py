# -*- coding: utf-8 -*-
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import pytest
from django.urls import resolve
from rest_framework.test import APIRequestFactory, force_authenticate

from core.exceptions import ValidationError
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
def test_platform_save_adopts_full_debug_from_the_explicit_scope(file_tool):
    template, scene = file_tool
    visible_scene = Scene.objects.create(name="Different platform visibility")
    scope = {"scope_type": "scene", "scope_id": str(scene.scene_id)}
    config = deepcopy(template.config)
    upstream = UpstreamResponse("application/json", b'{"count": 7}')
    with patch("services.web.tool.executor.tool.requests.request", return_value=upstream):
        sample_id = _debug(config, "full", context=scope)["data"]["execution_id"]
    config["output_config"]["last_debug_execution_id"] = str(sample_id)
    payload = {
        "namespace": NAMESPACE,
        "name": "Adopt a scoped debug sample",
        "tool_type": "api",
        "config": config,
        "visibility": {"visibility_type": "specific_scenes", "scene_ids": [visible_scene.scene_id]},
    }

    for missing_or_wrong_scope in ({}, {**scope, "scope_id": str(visible_scene.scene_id)}):
        with pytest.raises(ValidationError, match="调试样例不可用于当前工具或范围"):
            resources.CreatePlatformSceneTool().request({**payload, **missing_or_wrong_scope})
    saved = resources.CreatePlatformSceneTool().request({**payload, **scope})
    record = ToolExecution.objects.get(uid=sample_id)
    assert record.tool_uid == str(saved["uid"])
    assert record.scope_type == "scene"
    assert record.scope_id == str(scene.scene_id)

    edited = deepcopy(config)
    edited["api_config"]["url"] = "https://files.example.invalid/another-report"
    with pytest.raises(ValidationError, match="工具配置已变更"):
        resources.UpdatePlatformSceneTool().request(
            {"uid": saved["uid"], "namespace": NAMESPACE, "config": edited, **scope}
        )
    with patch("services.web.tool.executor.tool.requests.request", return_value=upstream):
        new_sample_id = _debug(edited, "full", context={**scope, "uid": saved["uid"]})["data"]["execution_id"]
    edited["output_config"]["last_debug_execution_id"] = str(new_sample_id)
    result = resources.UpdatePlatformSceneTool().request(
        {"uid": saved["uid"], "namespace": NAMESPACE, "config": edited, **scope}
    )
    assert result["version"] == 2
    tool = Tool.last_version_tool(saved["uid"])
    assert tool.config["output_config"]["last_debug_execution_id"] == str(new_sample_id)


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
@pytest.mark.parametrize("legacy", [False, True])
def test_editing_display_purpose_preserves_an_adopted_sample_for_another_editor(file_tool, legacy):
    tool, _ = file_tool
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

        upstream_change = deepcopy(updated)
        upstream_change["api_config"]["url"] = "https://another-origin.example/report"
        sample_change = deepcopy(updated)
        sample_change["output_config"]["last_debug_execution_id"] = str(uuid4())
        for config in (upstream_change, sample_change):
            rejected = edit(config)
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
        params = {"poll_params": {"task_id": "fixture-id"}}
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
        source="debug",
        execution_mode="sync",
        status="succeeded",
    )
    config = deepcopy(tool.config)
    config["output_config"]["last_debug_execution_id"] = str(record.uid)
    with pytest.raises(ValidationError):
        resources.CreatePlatformSceneTool().request(
            {"namespace": NAMESPACE, "name": "Other user's debug record", "tool_type": "api", "config": config}
        )
    record.refresh_from_db()
    assert record.tool_uid == ""
    assert not Tool.objects.filter(name="Other user's debug record").exists()
