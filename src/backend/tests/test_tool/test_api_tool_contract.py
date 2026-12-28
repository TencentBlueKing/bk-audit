# -*- coding: utf-8 -*-

from copy import deepcopy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from threading import Thread
from unittest.mock import MagicMock, patch
from urllib.parse import urlsplit

import pytest
from django.http import QueryDict
from django.urls import resolve
from pydantic import ValidationError
from requests.adapters import HTTPAdapter
from rest_framework.exceptions import ValidationError as SerializerValidationError
from rest_framework.request import Request
from rest_framework.test import APIRequestFactory, force_authenticate
from urllib3.response import HTTPResponse

from core.exceptions import PermissionException
from core.exceptions import ValidationError as BusinessValidationError
from services.web.common.scope_permission import ScopePermission
from services.web.scene.models import ResourceBinding, ResourceBindingScene, Scene
from services.web.tool import resources, serializers
from services.web.tool.constants import ApiToolConfig
from services.web.tool.exceptions import ToolExecutionUnavailable
from services.web.tool.models import Tool, ToolExecution
from services.web.tool.providers import ToolResourceProvider
from tests.test_tool.test_api_tool_files import NAMESPACE, USER, UpstreamResponse
from tests.test_tool.test_api_tool_files import file_tool as _file_tool

file_tool = _file_tool

API_PREFIX = "/api/v1/namespaces/sample/tool"
EXECUTION_ID = "a021f4e2-470b-4569-b9cb-6449490f2ffa"
ATTACHMENT_ID = "90b2a746-a5cf-4cb0-8750-e801abdb0416"


@pytest.fixture
def api_config():
    return {
        "api_config": {
            "url": "https://sample.example/v1/tasks",
            "method": "POST",
            "auth_config": {"method": "none"},
            "headers": [],
        },
        "input_variable": [
            {
                "raw_name": "period",
                "display_name": "日期区间",
                "description": "",
                "required": True,
                "is_show": True,
                "position": "body",
                "field_category": "time_range_select",
                "split_config": {"start_field": "start", "end_field": "end"},
            }
        ],
        "output_config": {"enable_grouping": False, "result_schema": {"tree_data": {"name": "root"}}},
    }


@pytest.fixture
def async_config(api_config):
    api_config["output_config"].update(
        {
            "response_mode": "async",
            "polling": {
                "task_id_path": "data.task_id",
                "poll_request": {
                    "method": "GET",
                    "url": "https://sample.example/v1/tasks/{task_id}",
                    "parameters": [{"name": "task_id", "position": "path", "source": "task_id"}],
                },
                "poll_response": {
                    "status_path": "data.status",
                    "success_values": ["SUCCESS"],
                    "result_path": "data.result",
                },
                "timeout_minutes": 60,
            },
        }
    )
    return api_config


def test_legacy_api_configuration_defaults_to_sync_and_milliseconds(api_config):
    config = ApiToolConfig.model_validate(api_config).model_dump(mode="json")
    assert config["output_config"]["response_mode"] == "sync"
    assert "display_purpose" not in config["output_config"]
    assert config["output_config"]["result_schema"]["tree_data"] == {"name": "root"}
    assert config["input_variable"][0]["split_config"]["output_format"] == "epoch_ms"


@pytest.mark.django_db
def test_saved_api_pagination_bypasses_only_default_value_checks_for_page_controls(file_tool):
    tool, scene = file_tool
    tool.config["output_config"].update(
        enable_pagination=True,
        pagination_config=[
            {
                "list_field": {"json_path": "rows", "raw_name": "rows", "display_name": "Rows"},
                "total_field": {"json_path": "total", "raw_name": "total", "display_name": "Total"},
                "page_param": {"raw_name": "page", "var_name": "pageNumber"},
                "page_size_param": {"raw_name": "page_size", "var_name": "pageSize"},
            }
        ],
    )
    tool.config = serializers.validate_api_tool_config(tool.config)
    tool.save(update_fields=["config"])
    variables = [
        {"raw_name": "condition", "value": "example"},
        {"raw_name": "page", "value": 2},
        {"raw_name": "page_size", "value": 5},
    ]
    request = {
        "namespace": NAMESPACE,
        "uid": tool.uid,
        "scope_type": "scene",
        "scope_id": str(scene.scene_id),
        "record_history": False,
        "params": {"tool_variables": variables},
    }
    response = UpstreamResponse("application/json", b'{"rows": [], "total": 9}')
    with patch("services.web.tool.executor.tool.requests.request", return_value=response) as upstream:
        result = resources.WebExecuteTool().request(request)
        assert result["data"]["result"] == {"rows": [], "total": 9}
        assert upstream.call_args.kwargs["params"] == {"pageNumber": 2, "pageSize": 5}
        variables.append({"raw_name": "undeclared", "value": 1})
        with pytest.raises(BusinessValidationError, match="undeclared"):
            resources.WebExecuteTool().request(request)
        upstream.assert_called_once()


@pytest.mark.django_db
@pytest.mark.parametrize("purpose", ["query", "analysis"])
@pytest.mark.parametrize(("mode", "fixture"), [("sync", "api_config"), ("async", "async_config")])
def test_api_display_purpose_is_independent_of_execution_mode(request, purpose, mode, fixture, monkeypatch):
    config = request.getfixturevalue(fixture)
    config["output_config"]["display_purpose"] = "obsolete-nested-value"
    payload = {"namespace": "sample", "tool_type": "api", "name": "Display contract", "config": config}
    if purpose == "analysis":
        payload["display_purpose"] = purpose
    monkeypatch.setattr(resources.GetToolDetail, "_is_tool_manager", lambda *args: True)

    scene = Scene.objects.create(name="Display contract")
    scope = {"scope_type": "scene", "scope_id": str(scene.scene_id)}
    if mode == "sync":
        created = resources.CreatePlatformSceneTool().request(payload)
    else:
        created = resources.CreateSceneScopeTool().request({**payload, "scene_id": scene.scene_id})
    detail = resources.GetToolDetail().request({"uid": created["uid"]})
    persisted = Tool.last_version_tool(created["uid"])

    assert {item["uid"]: item["display_purpose"] for item in resources.ListToolAll().request(scope)}[
        created["uid"]
    ] == purpose
    monkeypatch.setattr(ScopePermission, "get_scene_ids", lambda *args: [scene.scene_id])
    monkeypatch.setattr(ScopePermission, "get_system_ids", lambda *args: [])
    list_request = Request(APIRequestFactory().get(API_PREFIX, data=scope))
    listing = resources.ListTool().request(scope, _request=list_request)
    assert {item["uid"]: item["display_purpose"] for item in listing}[created["uid"]] == purpose
    assert persisted.display_purpose == detail["display_purpose"] == purpose
    assert detail["config"]["output_config"]["response_mode"] == mode
    assert "display_purpose" not in persisted.config["output_config"]
    assert "display_purpose" not in detail["config"]["output_config"]


@pytest.mark.django_db
@pytest.mark.parametrize("purpose", ["other", None, ""])
@pytest.mark.parametrize(
    "request_serializer", [serializers.ToolCreateRequestSerializer, serializers.ToolUpdateRequestSerializer]
)
def test_invalid_display_purpose_reports_the_top_level_field(api_config, purpose, request_serializer):
    tool = Tool.objects.create(namespace="sample", name="Existing", version=1, tool_type="api", config=api_config)
    serializer = request_serializer(
        data={"uid": tool.uid, "tool_type": "api", "name": "Invalid", "config": api_config, "display_purpose": purpose}
    )
    assert not serializer.is_valid()
    assert set(serializer.errors) == {"display_purpose"}


@pytest.mark.django_db
@pytest.mark.parametrize("new_purpose", [{}, {"display_purpose": "query"}])
def test_api_config_revision_copies_current_or_explicit_display_purpose(api_config, new_purpose):
    created = resources.CreatePlatformSceneTool().request(
        {
            "namespace": "sample",
            "tool_type": "api",
            "name": "Versioned display purpose",
            "config": api_config,
            "display_purpose": "analysis",
        }
    )
    uid = created["uid"]
    updated = resources.UpdatePlatformSceneTool().request({"uid": uid, "description": "Metadata only"})
    assert updated["version"] == 1
    assert Tool.last_version_tool(uid).display_purpose == "analysis"

    api_config["api_config"]["url"] = "https://sample.example/v2/tasks"
    revised = resources.UpdatePlatformSceneTool().request({"uid": uid, "config": api_config, **new_purpose})

    assert revised["version"] == 2
    assert list(Tool.objects.filter(uid=uid).order_by("version").values_list("display_purpose", flat=True)) == [
        "analysis",
        new_purpose.get("display_purpose", "analysis"),
    ]


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("tool_type", "config", "new_config", "extra"),
    [
        (
            "data_search",
            {"sql": "SELECT 1", "referenced_tables": [], "input_variable": [], "output_fields": []},
            {"sql": "SELECT 2", "referenced_tables": [], "input_variable": [], "output_fields": []},
            {"data_search_config_type": "sql"},
        ),
        ("bk_vision", {"uid": "vision-reference"}, {"uid": "new-vision-reference"}, {}),
    ],
)
def test_non_api_tool_can_edit_display_purpose_and_keeps_it_when_config_is_versioned(
    tool_type, config, new_config, extra, monkeypatch
):
    monkeypatch.setattr(resources.tool, "update_bkvision_config", lambda **kwargs: None)
    created = resources.CreatePlatformSceneTool().request(
        {"namespace": "sample", "tool_type": tool_type, "name": "Non-API tool", "config": config, **extra}
    )
    uid = created["uid"]
    assert Tool.last_version_tool(uid).display_purpose == "query"

    updated = resources.UpdatePlatformSceneTool().request({"uid": uid, "display_purpose": "analysis"})
    assert updated["version"] == 1
    assert Tool.last_version_tool(uid).display_purpose == "analysis"

    revised = resources.UpdatePlatformSceneTool().request({"uid": uid, "config": new_config})
    assert revised["version"] == 2
    assert resources.GetToolDetail().request({"uid": uid})["display_purpose"] == "analysis"


@pytest.mark.django_db
def test_existing_smart_page_accepts_display_purpose_in_scene_edit():
    scene = Scene.objects.create(name="Legacy smart page scene")
    tool = Tool.objects.create(
        namespace="sample",
        name="Legacy page",
        version=1,
        tool_type="smart_page",
        config={"default_value_overrides": {}},
    )
    binding = ResourceBinding.objects.create(resource_type="tool", resource_id=tool.uid, binding_type="scene_binding")
    ResourceBindingScene.objects.create(binding=binding, scene=scene)

    updated = resources.UpdateSceneScopeTool().request(
        {"uid": tool.uid, "scene_id": scene.scene_id, "config": tool.config, "display_purpose": "analysis"}
    )

    assert updated["version"] == 2
    assert resources.GetToolDetail().request({"uid": tool.uid})["display_purpose"] == "analysis"
    assert Tool.objects.get(uid=tool.uid, version=1).display_purpose == "query"

    create = serializers.SceneScopeToolCreateRequestSerializer(
        data={"name": "New smart page", "tool_type": "smart_page", "scene_id": scene.scene_id, "config": tool.config}
    )
    assert not create.is_valid()
    assert set(create.errors) == {"tool_type"}


def test_tool_display_purpose_does_not_change_iam_resource_attributes():
    schema = ToolResourceProvider().fetch_resource_type_schema()
    assert {"config", "tool_type", "version"} <= schema.properties.keys()
    assert "display_purpose" not in schema.properties


@pytest.mark.parametrize("interval", [60, 120])
def test_first_poll_must_precede_timeout(async_config, interval):
    polling = async_config["output_config"]["polling"]
    polling.update(timeout_minutes=1, poll_interval_seconds=interval)
    with pytest.raises(ValidationError, match="轮询间隔必须小于任务超时时间"):
        ApiToolConfig.model_validate(async_config)
    polling["poll_interval_seconds"] = 59
    assert ApiToolConfig.model_validate(async_config).output_config.polling.poll_interval_seconds == 59


@pytest.mark.parametrize("value", [True, False, "", ".", "..", 1.5, [], {}])
def test_save_rejects_invalid_literal_poll_path_before_submission(async_config, value):
    poll = async_config["output_config"]["polling"]["poll_request"]
    poll["url"] += "/{region}"
    poll["parameters"].append({"name": "region", "position": "path", "source": "literal", "value": value})
    with pytest.raises(SerializerValidationError, match="路径参数值") as error:
        serializers.validate_api_tool_config(async_config)
    assert "output_config.polling.poll_request.parameters.1" in error.value.detail["config"]


@pytest.mark.parametrize("position,value", [("path", 0), ("path", "cn"), ("query", False), ("body", False)])
def test_save_preserves_valid_literal_poll_values(async_config, position, value):
    poll = async_config["output_config"]["polling"]["poll_request"]
    poll["method"] = "POST"
    if position == "path":
        poll["url"] += "/{region}"
    poll["parameters"].append({"name": "region", "position": position, "source": "literal", "value": value})
    saved = serializers.validate_api_tool_config(async_config)
    actual = saved["output_config"]["polling"]["poll_request"]["parameters"][1]["value"]
    assert type(actual) is type(value) and actual == value


@pytest.mark.parametrize("query", ["task_id=old", "task_id=", "task_id", "lang=zh&task%5Fid=old"])
def test_poll_query_collision_rejected_on_save_and_trial(async_config, query):
    poll = async_config["output_config"]["polling"]["poll_request"]
    poll["url"] = f"https://sample.example/v1/tasks?{query}"
    poll["parameters"][0]["position"] = "query"
    with pytest.raises(SerializerValidationError, match="task_id"):
        serializers.validate_api_tool_config(async_config)

    params = {"debug_stage": "poll", "poll_params": [{"position": "query", "name": "task_id", "value": "new"}]}
    serializer = serializers.ToolExecuteDebugSerializer(
        data={"tool_type": "api", "config": async_config, "params": params}
    )
    assert not serializer.is_valid()
    assert "task_id" in str(serializer.errors["config"]["output_config.polling.poll_request"])


@pytest.mark.parametrize("stage", ["submit", "poll"])
@pytest.mark.parametrize("key", ["app_code", "app%5Fsecret", "operator"])
def test_ieop_get_rejects_inline_auth_keys_on_save_and_trial(async_config, stage, key):
    submit = async_config["api_config"]
    submit["auth_config"] = {
        "method": "ieop_auth",
        "config": {"app_code": "sample", "app_secret": "test", "secret_id": "sample", "secret_key": "test"},
    }
    request = submit if stage == "submit" else async_config["output_config"]["polling"]["poll_request"]
    request["method"] = "GET"
    request["url"] += f"?page=1&{key}="
    params = {"debug_stage": stage}
    if stage == "poll":
        params["poll_params"] = [{"position": "path", "name": "task_id", "value": "sample-id"}]
    with pytest.raises(SerializerValidationError, match="URL"):
        serializers.validate_api_tool_config(async_config)
    trial = serializers.ToolExecuteDebugSerializer(data={"tool_type": "api", "config": async_config, "params": params})
    assert not trial.is_valid()
    assert "URL" in str(trial.errors["config"])

    request["method"] = "POST"
    serializers.validate_api_tool_config(async_config)
    request["method"] = "GET"
    submit["auth_config"] = {"method": "none"}
    serializers.validate_api_tool_config(async_config)


@pytest.mark.parametrize("method, position", [("GET", "query"), ("POST", "body")])
@pytest.mark.parametrize("name", ["app_code", "app_secret", "operator"])
def test_ieop_poll_uses_poll_method_to_reserve_auth_parameters(async_config, method, position, name):
    async_config["api_config"]["method"] = "POST" if method == "GET" else "GET"
    async_config["api_config"]["auth_config"] = {
        "method": "ieop_auth",
        "config": {"app_code": "sample", "app_secret": "test", "secret_id": "sample", "secret_key": "test"},
    }
    poll = async_config["output_config"]["polling"]["poll_request"]
    poll.update(method=method, url="https://sample.example/v1/tasks")
    mapping = poll["parameters"][0]
    mapping.update(position=position, name=name)
    with pytest.raises(SerializerValidationError, match=rf"{position}\.{name}"):
        serializers.validate_api_tool_config(async_config)

    params = {"debug_stage": "poll", "poll_params": [{"position": position, "name": name, "value": "sample-id"}]}
    trial = serializers.ToolExecuteDebugSerializer(data={"tool_type": "api", "config": async_config, "params": params})
    assert not trial.is_valid()
    assert f"{position}.{name}" in str(trial.errors["config"])

    # 同名路径参数不参与认证写入，仍可用作任务 ID。
    mapping["position"] = "path"
    poll["url"] += "/{" + name + "}"
    serializers.validate_api_tool_config(async_config)


def test_poll_url_preserves_unrelated_query_and_same_name_in_other_positions(async_config):
    poll = async_config["output_config"]["polling"]["poll_request"]
    poll["url"] += "?task_id=static&lang=zh"
    poll["parameters"].append({"name": "region", "position": "query", "source": "literal", "value": "cn"})
    saved = serializers.validate_api_tool_config(async_config)
    assert saved["output_config"]["polling"]["poll_request"]["url"] == poll["url"]


@pytest.mark.parametrize("path", ["/{{v1}}/{task_id}", "/{task_id:}", "/{task_id!s}", "/{task_id"])
def test_poll_path_rejects_unsupported_syntax_on_save_and_trial(async_config, path):
    poll = async_config["output_config"]["polling"]["poll_request"]
    poll["url"] = "https://sample.example" + path
    with pytest.raises(SerializerValidationError, match="命名占位符"):
        serializers.validate_api_tool_config(async_config)
    trial = serializers.ToolExecuteDebugSerializer(
        data={
            "tool_type": "api",
            "config": async_config,
            "params": {"debug_stage": "poll", "poll_params": [{"position": "path", "name": "task_id", "value": "123"}]},
        }
    )
    assert not trial.is_valid()
    assert "命名占位符" in str(trial.errors["config"])


def test_ieop_poll_rejects_data_body_on_save_and_trial(async_config):
    async_config["api_config"]["auth_config"] = {
        "method": "ieop_auth",
        "config": {"app_code": "sample", "app_secret": "test", "secret_id": "sample", "secret_key": "test"},
    }
    poll = async_config["output_config"]["polling"]["poll_request"]
    poll.update(method="POST", url="https://sample.example/v1/tasks")
    poll["parameters"][0].update(position="body", name="data")
    with pytest.raises(SerializerValidationError, match=r"body\.data"):
        serializers.validate_api_tool_config(async_config)
    trial = serializers.ToolExecuteDebugSerializer(
        data={
            "tool_type": "api",
            "config": async_config,
            "params": {"debug_stage": "poll", "poll_params": [{"position": "body", "name": "data", "value": "123"}]},
        }
    )
    assert not trial.is_valid()
    assert "body.data" in str(trial.errors["config"])


def test_async_configuration_accepts_polling_and_defaults_to_ten_seconds(async_config):
    config = ApiToolConfig.model_validate(async_config).model_dump(mode="json")
    assert config["output_config"]["polling"]["poll_interval_seconds"] == 10
    assert config["output_config"]["polling"]["poll_request"]["parameters"][0]["source"] == "task_id"


@pytest.mark.parametrize(
    "field,value",
    [
        ("poll_interval_seconds", 9),
        ("poll_interval_seconds", 3601),
        ("timeout_minutes", 0),
        ("timeout_minutes", 10081),
        (
            "poll_request",
            {
                "url": "https://foreign.example/v1/tasks/{task_id}",
                "method": "GET",
                "parameters": [{"name": "task_id", "position": "path", "source": "task_id"}],
            },
        ),
        (
            "poll_request",
            {
                "url": "https://sample.example/v1/tasks/{unbound}",
                "method": "GET",
                "parameters": [{"name": "task_id", "position": "path", "source": "task_id"}],
            },
        ),
        (
            "poll_request",
            {
                "url": "https://sample.example/v1/tasks",
                "method": "GET",
                "parameters": [{"name": "task_id", "position": "body", "source": "task_id"}],
            },
        ),
        ("poll_response", {"status_path": "state", "success_values": ["OK"], "failure_values": ["OK"]}),
    ],
)
def test_async_configuration_rejects_invalid_polling(async_config, field, value):
    async_config["output_config"]["polling"][field] = value
    with pytest.raises(ValidationError):
        ApiToolConfig.model_validate(async_config)


@pytest.mark.parametrize(
    ("suffix", "method", "action", "identifier"),
    [
        ("executions/", "get", "list", None),
        (f"executions/{EXECUTION_ID}/", "get", "retrieve", "execution_id"),
        (f"execution_attachments/{ATTACHMENT_ID}/", "get", "retrieve", "attachment_id"),
        ("data_sources/", "get", "list", None),
        ("data_sources/query/", "post", "query", None),
        ("existing-tool/", "get", "retrieve", "uid"),
        ("existing-tool/execute/", "post", "execute", "uid"),
        ("tool_execute_debug/", "post", "tool_execute_debug", None),
    ],
)
def test_namespaced_routes_resolve_without_falling_into_tool_detail(suffix, method, action, identifier):
    route = resolve(f"{API_PREFIX}/{suffix}")
    assert route.func.actions[method] == action
    assert set(route.kwargs) - {"api_version"} == {"namespace"} | ({identifier} if identifier else set())


def test_history_scope_omitted_and_explicit_blank_are_distinct():
    assert hasattr(serializers, "ToolExecutionListRequestSerializer")
    request_serializer = serializers.ToolExecutionListRequestSerializer
    absent = request_serializer(data=QueryDict("namespace=sample&source=square"))
    assert absent.is_valid(), absent.errors
    assert absent.validated_data["source"] == "square"
    assert "scope_type" not in absent.validated_data

    blank = request_serializer(data=QueryDict("namespace=sample&scope_type="))
    assert blank.is_valid(), blank.errors
    assert blank.validated_data["scope_type"] == ""
    assert blank.validated_data["scope_id"] == ""

    orphan_id = request_serializer(data=QueryDict("namespace=sample&scope_id=17"))
    assert not orphan_id.is_valid()


@pytest.mark.django_db
@pytest.mark.parametrize("stage", ["submit", "poll", "full"])
def test_debug_reports_invalid_time_range_field_without_echoing_config(async_config, stage):
    path = f"{API_PREFIX}/tool_execute_debug/"
    route = resolve(path)
    async_config["input_variable"][0]["split_config"]["start_field"] = ""
    async_config["api_config"]["headers"] = [{"key": "Authorization", "value": "private-test-token"}]
    request = APIRequestFactory().post(
        path, {"tool_type": "api", "config": async_config, "params": {"debug_stage": stage}}, format="json"
    )
    force_authenticate(request, user=MagicMock(username=USER, is_authenticated=True))
    with (
        patch("apps.permission.handlers.service.PermissionService.is_allowed", return_value=True),
        patch("services.web.tool.executor.tool.requests.request") as upstream,
    ):
        response = route.func(request, **route.kwargs)
    upstream.assert_not_called()
    assert response.status_code == 400
    assert "input_variable.0.time_range_select.split_config.start_field" in str(response.data)
    assert "private-test-token" not in str(response.data)


def test_submit_reports_discriminator_without_echoing_invalid_value(api_config):
    api_config["input_variable"][0]["field_category"] = "private-test-tag"
    serializer = serializers.ToolExecuteDebugSerializer(
        data={"tool_type": "api", "config": api_config, "params": {"debug_stage": "submit"}}
    )
    assert not serializer.is_valid()
    assert "input_variable.0.field_category" in serializer.errors["config"]
    assert "private-test-tag" not in str(serializer.errors)


@pytest.mark.parametrize(
    ("url", "field"),
    [
        (None, "output_config.polling.poll_request"),
        ("https://other.example/{task_id}", "output_config.polling.poll_request.url"),
    ],
)
def test_poll_trial_identifies_missing_or_cross_origin_request(async_config, url, field):
    polling = async_config["output_config"]["polling"]
    if url is None:
        del polling["poll_request"]
    else:
        polling["poll_request"]["url"] = url
    serializer = serializers.ToolExecuteDebugSerializer(
        data={"tool_type": "api", "config": async_config, "params": {"debug_stage": "poll"}}
    )
    assert not serializer.is_valid()
    assert field in serializer.errors["config"]


def test_debug_stages_read_hand_entered_poll_values_without_a_response_mapping(async_config):
    config = deepcopy(async_config)
    del config["output_config"]["polling"]["poll_response"]
    payload = {"tool_type": "api", "config": config, "uid": "tool-17", "scene_id": 17}
    serializer = serializers.ToolExecuteDebugSerializer(
        data={
            **payload,
            "params": {
                "debug_stage": "poll",
                "poll_params": [{"position": "path", "name": "task_id", "value": "sample-upstream"}],
            },
        }
    )
    assert serializer.is_valid(), serializer.errors
    assert serializer.validated_data["uid"] == "tool-17"
    assert serializer.validated_data["scene_id"] == 17
    assert serializer.validated_data["params"]["poll_params"] == [
        {"position": "path", "name": "task_id", "value": "sample-upstream"}
    ]

    missing = serializers.ToolExecuteDebugSerializer(data={**payload, "params": {"debug_stage": "poll"}})
    assert not missing.is_valid()


@pytest.mark.parametrize("params", [{}, {"debug_stage": "full"}])
def test_debug_serializer_keeps_explicit_stage_without_internal_fields(api_config, params):
    serializer = serializers.ToolExecuteDebugSerializer(
        data={"tool_type": "api", "config": api_config, "params": params}
    )
    assert serializer.is_valid(), serializer.errors
    assert serializer.validated_data == {"tool_type": "api", "config": api_config, "params": params}


def test_candidate_query_requires_exactly_one_locator():
    assert hasattr(serializers, "ToolDataSourceQueryRequestSerializer")
    request_serializer = serializers.ToolDataSourceQueryRequestSerializer
    common = {"namespace": "sample", "scope_type": "scene", "scope_id": "17", "params": {"rtx": "alice"}}
    for locator in ({"uid": "tool-17", "raw_name": "game_biz"}, {"data_source_uid": EXECUTION_ID}):
        serializer = request_serializer(data={**common, **locator})
        assert serializer.is_valid(), serializer.errors
    for locator in (
        {"uid": "tool-17"},
        {"raw_name": "game_biz"},
        {"uid": "tool-17", "raw_name": "game_biz", "data_source_uid": EXECUTION_ID},
        {"data_source_uid": EXECUTION_ID, "parent_values": {"employee": "alice"}},
    ):
        serializer = request_serializer(data={**common, **locator})
        assert not serializer.is_valid()


@pytest.mark.django_db
def test_detail_redacts_poll_requests_from_regular_users(async_config):
    async_config["output_config"]["display_purpose"] = "query"
    tool = Tool.objects.create(
        namespace="sample",
        name="contract example",
        version=1,
        tool_type="api",
        config=async_config,
        display_purpose="analysis",
    )
    detail = resources.GetToolDetail().request({"uid": tool.uid})
    output = detail["config"]["output_config"]

    assert detail["display_purpose"] == "analysis"
    assert detail["config"]["api_config"] is None
    assert output["response_mode"] == "async"
    assert "display_purpose" not in output
    assert "polling" not in output


@pytest.mark.django_db
def test_async_execution_returns_unavailable_before_calling_upstream(async_config):
    tool = Tool.objects.create(
        namespace="sample", name="contract example", version=1, tool_type="api", config=async_config
    )
    with patch("services.web.tool.executor.tool.requests.request") as upstream:
        with pytest.raises(Exception) as error:
            resources.ExecuteTool().request(
                {
                    "uid": tool.uid,
                    "params": {
                        "tool_variables": [
                            {"raw_name": "period", "value": [1793462400000, 1794067200000]},
                        ]
                    },
                }
            )

    assert getattr(error.value, "STATUS_CODE", None) == 501
    upstream.assert_not_called()


@pytest.mark.django_db
def test_explicit_pagination_execution_requires_scope_but_omission_keeps_legacy_sync(file_tool):
    tool, _ = file_tool
    payload = {"uid": tool.uid, "params": {"tool_variables": [{"raw_name": "condition", "value": "example"}]}}
    upstream = MagicMock(status_code=200)
    upstream.json.return_value = {"count": 7}
    with patch("services.web.tool.executor.tool.requests.request", return_value=upstream) as execute:
        with pytest.raises(BusinessValidationError, match="必须指定当前范围"):
            resources.WebExecuteTool().request({**payload, "record_history": False})
        execute.assert_not_called()

        result = resources.WebExecuteTool().request(payload)
    assert result["data"]["result"] == {"count": 7}


@pytest.mark.parametrize("body", [QueryDict("uid=tool&params.example=value"), {"uid": "tool", "params": {}}])
def test_web_execution_serializer_preserves_an_omitted_history_option(body):
    serializer = serializers.WebExecuteToolRequestSerializer(data=body)
    assert serializer.is_valid(), serializer.errors
    assert "record_history" not in serializer.validated_data


def test_legacy_debug_keeps_sync_result_shape_and_only_passes_input_values(api_config):
    response = MagicMock(status_code=200)
    response.json.return_value = {"items": [{"name": "sample"}]}
    variables = [{"raw_name": "period", "value": [1793462400000, 1794067200000]}]
    with patch("services.web.tool.executor.tool.requests.request", return_value=response) as upstream:
        result = resources.ToolExecuteDebug().request(
            {
                "tool_type": "api",
                "config": api_config,
                "params": {"tool_variables": variables},
            }
        )

    assert result == {
        "tool_type": "api",
        "data": {
            "status_code": 200,
            "err_type": "none",
            "message": "",
            "result": {"items": [{"name": "sample"}]},
        },
    }
    assert upstream.call_args.kwargs["json"] == {"start": 1793462400000, "end": 1794067200000}


def test_submit_trial_accepts_draft_before_response_mapping(api_config):
    config = {key: api_config[key] for key in ("api_config", "input_variable")}
    serializer = serializers.ToolExecuteDebugSerializer(
        data={
            "tool_type": "api",
            "config": config,
            "params": {"debug_stage": "submit"},
        }
    )

    assert serializer.is_valid(), serializer.errors
    assert serializer.validated_data["params"]["debug_stage"] == "submit"


@pytest.mark.parametrize("result_schema", [{}, {"tree_data": {"name": "root"}}])
@pytest.mark.django_db
def test_create_and_read_keep_legacy_result_schema_shape(api_config, result_schema):
    api_config["output_config"]["result_schema"] = result_schema
    result = resources.CreateTool().request({"tool_type": "api", "name": "compatibility", "config": api_config})
    saved = resources.GetToolDetail().request({"uid": result["uid"]})

    assert saved["config"]["output_config"]["result_schema"] == result_schema


def test_hidden_history_summary_does_not_render_its_value():
    result = serializers.ToolExecutionInputSummarySerializer(
        instance={
            "raw_name": "secret_field",
            "display_name": "隐藏条件",
            "hidden": True,
            "refillable": True,
            "value": "private",
        }
    ).data

    assert result == {"raw_name": "secret_field", "display_name": "隐藏条件", "hidden": True, "refillable": False}


@pytest.mark.django_db
def test_rejected_risk_caller_stops_before_execution(async_config):
    tool = Tool.objects.create(namespace="sample", name="risk example", version=1, tool_type="api", config=async_config)
    with (
        patch("services.web.common.caller_permission.RiskCallerPermission.has_permission", return_value=False),
        patch("services.web.tool.executor.tool.requests.request") as upstream,
        patch("services.web.tool.tasks.poll_api_tool_execution.apply_async") as dispatch,
        pytest.raises(PermissionException),
    ):
        resources.WebExecuteTool().request(
            {
                "uid": tool.uid,
                "caller_resource_type": "risk",
                "caller_resource_id": "sample-risk",
                "params": {},
            }
        )

    upstream.assert_not_called()
    dispatch.assert_not_called()
    assert not ToolExecution.objects.filter(tool_uid=tool.uid).exists()


@pytest.mark.django_db
def test_legacy_risk_context_keeps_its_sync_route(api_config):
    tool = Tool.objects.create(namespace="sample", name="risk example", version=1, tool_type="api", config=api_config)
    response = MagicMock(status_code=200)
    response.json.return_value = {"items": [{"name": "sample"}]}

    with (
        patch("services.web.common.caller_permission.RiskCallerPermission.has_permission", return_value=True),
        patch("services.web.tool.executor.tool.requests.request", return_value=response) as upstream,
    ):
        result = resources.WebExecuteTool().request(
            {
                "namespace": "sample",
                "uid": tool.uid,
                "caller_resource_type": "risk",
                "caller_resource_id": "sample-risk",
                "scope_type": "scene",
                "scope_id": "17",
                "record_history": True,
                "params": {"tool_variables": [{"raw_name": "period", "value": [1793462400000, 1794067200000]}]},
            }
        )

    assert result["data"]["result"] == {"items": [{"name": "sample"}]}
    assert upstream.call_args.kwargs["json"] == {"start": 1793462400000, "end": 1794067200000}


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("resource_class", "caller"),
    [
        (resources.ExecuteToolAPIGW, {}),
        (resources.MCPExecuteTool, {}),
        (resources.WebExecuteTool, {"caller_resource_type": "risk", "caller_resource_id": "sample-risk"}),
    ],
)
def test_legacy_entrypoints_reject_async_before_upstream(async_config, resource_class, caller):
    tool = Tool.objects.create(
        namespace="sample", name="async example", version=1, tool_type="api", config=async_config
    )
    with (
        patch("services.web.common.caller_permission.RiskCallerPermission.has_permission", return_value=True),
        patch("services.web.tool.executor.tool.requests.request") as upstream,
    ):
        with pytest.raises(ToolExecutionUnavailable):
            resource_class().request({"uid": tool.uid, "params": {}, **caller})

    upstream.assert_not_called()


@pytest.mark.django_db
def test_draft_query_does_not_resolve_a_source_in_another_namespace():
    from services.web.tool.models import ToolDataSource

    source = ToolDataSource.objects.create(namespace="other", name="fixture", sql_template="SELECT 1")
    with patch("services.web.tool.resources.data_sources.require_tool_management_scope", return_value=None):
        with pytest.raises(resources.ToolDataSourceDoesNotExist):
            resources.QueryToolDataSource().request(
                {"namespace": "sample", "data_source_uid": source.uid, "params": {}}
            )


def test_new_web_scope_rejects_conflicting_query_and_body(api_config):
    path = f"{API_PREFIX}/test-tool/execute/"
    route = resolve(path)
    request = APIRequestFactory().post(
        f"{path}?scope_type=scene&scope_id=16",
        {
            "tool_type": "api",
            "config": api_config,
            "scope_type": "scene",
            "scope_id": "17",
        },
    )
    force_authenticate(request, user=MagicMock(is_authenticated=True))
    with (
        patch.object(route.func.cls, "get_permissions", return_value=[]),
        patch("services.web.tool.executor.tool.requests.request") as upstream,
    ):
        response = route.func(request, **route.kwargs)

    assert response.status_code == 400
    upstream.assert_not_called()


@pytest.mark.parametrize("stage", [None, "full", "submit"])
def test_debug_rejects_generic_async_header_only_for_extended_protocol(api_config, stage):
    path = f"{API_PREFIX}/tool_execute_debug/"
    route = resolve(path)
    request = APIRequestFactory().post(
        path,
        {
            "tool_type": "api",
            "config": api_config,
            "params": {"debug_stage": stage} if stage else {},
        },
        HTTP_X_ASYNC_TASK="1",
    )
    force_authenticate(request, user=MagicMock(is_authenticated=True))
    with (
        patch.object(route.func.cls, "get_permissions", return_value=[]),
        patch(
            "bk_resource.base.run_perform_request.apply_async", return_value=MagicMock(id="generic-task")
        ) as dispatch,
    ):
        response = route.func(request, **route.kwargs)

    assert response.status_code == (400 if stage else 200)
    assert dispatch.call_count == (0 if stage else 1)
    if stage is None:
        assert dispatch.call_args.kwargs["args"][0] == "tool.resources.ToolExecuteDebug"


@pytest.mark.django_db
@pytest.mark.parametrize("request_options", [{}, {"record_history": False}, {"scope_type": "cross_scene"}])
def test_web_execution_blocks_framework_dispatch_for_extended_requests(file_tool, request_options):
    tool, _ = file_tool
    path = f"{API_PREFIX}/{tool.uid}/execute/"
    route = resolve(path)
    request = APIRequestFactory().post(path, {"params": {}, **request_options}, HTTP_X_ASYNC_TASK="1")
    force_authenticate(request, user=MagicMock(is_authenticated=True))
    with (
        patch.object(route.func.cls, "get_permissions", return_value=[]),
        patch(
            "bk_resource.base.run_perform_request.apply_async", return_value=MagicMock(id="generic-task")
        ) as dispatch,
    ):
        response = route.func(request, **route.kwargs)

    if request_options:
        assert response.status_code == 400
        dispatch.assert_not_called()
    else:
        assert response.status_code == 200
        assert dispatch.call_args.kwargs["args"][0] == "tool.resources.WebExecuteTool"


@pytest.mark.django_db
@pytest.mark.parametrize("extended", [False, True])
@pytest.mark.parametrize(("redirect_code", "result_method"), [(302, "GET"), (307, "POST")])
def test_sync_follows_same_origin_redirect(file_tool, extended, redirect_code, result_method):
    tool, scene = file_tool
    calls = []

    class UpstreamHandler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.handle_request()

        def do_POST(self):
            self.handle_request()

        def handle_request(self):
            body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
            calls.append((self.command, self.path, body))
            if self.path == "/start":
                self.send_response(redirect_code)
                self.send_header("Location", "/result")
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=iso-8859-1")
            self.end_headers()
            self.wfile.write('{"status": "café"}'.encode("iso-8859-1"))

        def log_message(self, format, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), UpstreamHandler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            tool.config["api_config"]["url"] = f"http://127.0.0.1:{server.server_port}/start"
            tool.save(update_fields=["config"])
            data = resources.WebExecuteTool().request(
                {
                    "namespace": NAMESPACE,
                    "uid": tool.uid,
                    **(
                        {"scope_type": "scene", "scope_id": str(scene.scene_id), "record_history": True}
                        if extended
                        else {}
                    ),
                    "params": {"tool_variables": [{"raw_name": "condition", "value": "example"}]},
                }
            )
        finally:
            server.shutdown()
            thread.join()

    assert calls[0] == ("POST", "/start", b'{"filter": "example"}')
    assert calls[1] == (result_method, "/result", calls[0][2] if result_method == "POST" else b"")
    assert len(calls) == 2
    assert data == {
        "tool_type": "api",
        "data": {"status_code": 200, "result": {"status": "café"}, "err_type": "none", "message": ""},
    }
    assert list(
        ToolExecution.objects.filter(namespace=NAMESPACE, tool_uid=tool.uid, created_by=USER).values_list(
            "status", flat=True
        )
    ) == (["succeeded"] if extended else [])


@pytest.mark.django_db
@pytest.mark.parametrize("extended", [False, True])
@pytest.mark.parametrize(
    "location",
    ["http://upstream.invalid/result", "https://upstream.invalid:8443/result", "//other.invalid/result"],
)
def test_sync_rejects_redirect_to_a_different_origin(file_tool, extended, location, monkeypatch):
    tool, scene = file_tool
    tool.config["api_config"]["url"] = "https://upstream.invalid/start"
    tool.save(update_fields=["config"])
    paths = []

    def send(adapter, request, **kwargs):
        path = urlsplit(request.url).path
        paths.append(path)
        headers = {"Location": "https://UPSTREAM.invalid:443/next" if path == "/start" else location}
        if path == "/result":
            return adapter.build_response(request, HTTPResponse(status=200, body=BytesIO(b"{}")))
        return adapter.build_response(request, HTTPResponse(status=307, headers=headers, body=BytesIO()))

    monkeypatch.setattr(HTTPAdapter, "send", send)
    result = resources.WebExecuteTool().request(
        {
            "namespace": NAMESPACE,
            "uid": tool.uid,
            **({"scope_type": "scene", "scope_id": str(scene.scene_id), "record_history": True} if extended else {}),
            "params": {"tool_variables": [{"raw_name": "condition", "value": "example"}]},
        }
    )["data"]
    assert paths == ["/start", "/next"]
    assert result["status_code"] == 500
    assert result["err_type"] == "request_error"
    assert result["result"] is None
    assert list(
        ToolExecution.objects.filter(namespace=NAMESPACE, tool_uid=tool.uid, created_by=USER).values_list(
            "status", flat=True
        )
    ) == (["failed"] if extended else [])


@pytest.mark.django_db
def test_extended_execution_reports_variable_location_without_echoing_input(file_tool):
    tool, scene = file_tool
    path = f"/api/v1/namespaces/{NAMESPACE}/tool/{tool.uid}/execute/"
    route = resolve(path)
    request = APIRequestFactory().post(
        path,
        {
            "scope_type": "scene",
            "scope_id": str(scene.scene_id),
            "params": {"tool_variables": [{"value": "private-test-value"}]},
        },
        format="json",
    )
    force_authenticate(request, user=MagicMock(is_authenticated=True, username=USER))
    with (
        patch.object(route.func.cls, "get_permissions", return_value=[]),
        patch("services.web.tool.executor.tool.requests.request") as upstream,
    ):
        response = route.func(request, **route.kwargs)

    assert response.status_code == 400, response.data
    assert "params.tool_variables.0.raw_name" in str(response.data)
    assert "private-test-value" not in str(response.data)
    upstream.assert_not_called()
    assert not ToolExecution.objects.filter(tool_uid=tool.uid).exists()


def test_resource_package_preserves_task_import_paths():
    """旧消息通过包入口定位类，后台管理与执行入口都要保持原任务名。"""
    from services.web.tool.resources.execution import WebExecuteTool
    from services.web.tool.resources.tool import CreateTool

    for resource_class in (CreateTool, WebExecuteTool):
        assert getattr(resources, resource_class.__name__) is resource_class
        assert resource_class.__module__ == "services.web.tool.resources"
