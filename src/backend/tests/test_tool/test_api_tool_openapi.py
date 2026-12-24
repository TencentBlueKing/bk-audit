# -*- coding: utf-8 -*-

from io import BytesIO
from unittest.mock import Mock, patch

import pytest
import yaml
from django.urls import resolve
from drf_spectacular.validation import validate_schema
from rest_framework.exceptions import NotFound
from rest_framework.test import APIRequestFactory, force_authenticate

from core.exceptions import ApiResultError

TOOL_PATH = "/api/v1/namespaces/{namespace}/tool"
EXECUTION_ID = "a021f4e2-470b-4569-b9cb-6449490f2ffa"


@pytest.fixture(scope="module")
def schema():
    path = "/api/schema/"
    request = APIRequestFactory().get(path)
    request.user = Mock(is_staff=True, is_authenticated=True)
    response = resolve(path).func(request)
    response.render()
    assert response.status_code == 200
    return yaml.safe_load(response.content)


def _component(schema, field):
    if "allOf" in field and len(field["allOf"]) == 1:
        return _component(schema, field["allOf"][0])
    if "$ref" in field:
        return schema["components"]["schemas"][field["$ref"].rsplit("/", 1)[-1]]
    return field


def _response_data(operation):
    return operation["responses"]["200"]["content"]["application/json"]["schema"]["properties"]["data"]


def test_frontend_swagger_explains_how_to_follow_an_async_execution(schema):
    paths = schema["paths"]
    expected = {
        ("/{uid}/execute/", "post"): ("执行工具（同步或异步）", "HTTP 200 不表示任务完成"),
        ("/tool_execute_debug/", "post"): ("调试 API 工具", "不记历史"),
        ("/executions/", "get"): ("查询执行历史", "当前登录人"),
        ("/executions/{execution_id}/", "get"): ("查看或恢复一次执行", "同一个 execution_id"),
        ("/execution_attachments/{attachment_id}/", "get"): ("下载或预览执行附件", "错误仍为 JSON"),
        ("/data_sources/", "get"): ("列出可用共享数据源", "依赖声明"),
        ("/data_sources/query/", "post"): ("按表单依赖查询候选", "items"),
    }
    for (path, method), (summary, phrase) in expected.items():
        operation = paths[f"{TOOL_PATH}{path}"][method]
        assert operation["summary"] == summary
        assert phrase in operation["description"]
        assert "框架阶段" not in operation["responses"]["501"]["description"]
    for path in ("/{uid}/execute/", "/tool_execute_debug/", "/data_sources/query/"):
        assert "single_person_select" in paths[f"{TOOL_PATH}{path}"]["post"]["description"]
    execution = paths[f"{TOOL_PATH}/{{uid}}/execute/"]["post"]["description"]
    for path in ("/{uid}/execute/", "/tool_execute_debug/"):
        description = paths[f"{TOOL_PATH}{path}"]["post"]["description"]
        assert "原样返回" in description and "error.message" in description
    detail = paths[f"{TOOL_PATH}/executions/{{execution_id}}/"]["get"]["description"]
    assert "result_path" in detail and "upstream_response" in detail
    assert "scope_type" in execution and "scope_id" in execution
    assert "sort=-duration_ms,-submitted_at" in paths[f"{TOOL_PATH}/executions/"]["get"]["description"]


def test_candidate_schema_preserves_json_scalar_types(schema):
    properties = schema["components"]["schemas"]["ToolDataSourceCandidate"]["properties"]
    assert {variant["type"] for variant in properties["value"]["oneOf"]} == {"string", "number", "boolean"}
    assert properties["label"]["type"] == "string"


@pytest.mark.parametrize(
    ("suffix", "method"),
    [
        ("/platform/", "post"),
        ("/scene/", "post"),
        ("/platform/{id}/", "put"),
        ("/scene/{uid}/", "put"),
    ],
)
def test_swagger_declares_tool_display_purpose_at_top_level(schema, suffix, method):
    operation = schema["paths"][f"{TOOL_PATH}{suffix}"][method]
    body = _component(schema, operation["requestBody"]["content"]["application/json"]["schema"])
    field = body["properties"]["display_purpose"]

    assert set(_component(schema, field)["enum"]) == {"query", "analysis"}
    if method == "post":
        assert field["default"] == "query"
    else:
        assert "default" not in field
    assert "display_purpose" not in body.get("required", [])
    assert "display_purpose" not in schema["components"]["schemas"]["ApiOutputConfiguration"]["properties"]


@pytest.mark.parametrize("component", ["ToolListResponse", "ToolListAllResponse", "ToolRetrieveResponse"])
def test_swagger_advertises_display_purpose_on_web_reads(schema, component):
    field = schema["components"]["schemas"][component]["properties"]["display_purpose"]
    assert set(_component(schema, field)["enum"]) == {"query", "analysis"}
    assert field["default"] == "query"
    assert not field.get("nullable")


@pytest.mark.parametrize(("suffix", "method"), [("/platform/", "post"), ("/platform/{id}/", "put")])
def test_platform_save_schema_has_visibility_without_page_scope(schema, suffix, method):
    operation = schema["paths"][f"{TOOL_PATH}{suffix}"][method]
    body = _component(schema, operation["requestBody"]["content"]["application/json"]["schema"])
    assert "visibility" in body["properties"]
    assert {"scope_type", "scope_id", "scene_id"}.isdisjoint(body["properties"])


def test_history_schema_uses_actual_pagination_and_public_record_shape(schema):
    paths = schema["paths"]
    operations = [paths[f"{TOOL_PATH}/executions/"]["get"], paths[f"{TOOL_PATH}/executions/{{execution_id}}/"]["get"]]
    listing, detail = operations
    assert listing["operationId"] != detail["operationId"]
    parameters = [(param["in"], param["name"]) for param in listing["parameters"]]
    assert len(parameters) == len(set(parameters))
    assert set(parameters) == {
        ("path", "namespace"),
        ("query", "source"),
        ("query", "tool_uid"),
        ("query", "execution_mode"),
        ("query", "sort"),
        ("query", "scope_type"),
        ("query", "scope_id"),
        ("query", "page"),
        ("query", "page_size"),
    }
    scope_type = next(param["schema"] for param in listing["parameters"] if param["name"] == "scope_type")
    assert "" in scope_type["enum"]

    page = _component(schema, _response_data(listing))
    assert set(page["properties"]) == {"page", "num_pages", "total", "results"}
    assert page["properties"]["results"]["type"] == "array"
    assert {(param["in"], param["name"]) for param in detail["parameters"]} == {
        ("path", "namespace"),
        ("path", "execution_id"),
    }

    record = _component(schema, _response_data(detail))["properties"]
    status = _component(schema, record["status"])
    assert set(status["enum"]) == {"submitting", "processing", "succeeded", "failed", "timed_out", "submit_unknown"}
    assert record["finished_at"]["nullable"]
    assert record["result"]["nullable"]
    exchanges = _component(schema, record["upstream_response"])["properties"]
    assert set(exchanges) == {"submit", "poll"}
    for stage in exchanges.values():
        assert set(_component(schema, stage)["properties"]) == {
            "http_status",
            "response",
            "response_bytes",
            "response_truncated",
        }
    assert {"id", "context_data", "input_data", "storage_key"}.isdisjoint(record)


def test_execution_and_debug_success_remain_200_and_keep_legacy_response(schema):
    paths = schema["paths"]
    execute = paths[f"{TOOL_PATH}/{{uid}}/execute/"]["post"]
    debug = paths[f"{TOOL_PATH}/tool_execute_debug/"]["post"]

    for operation in (execute, debug):
        assert {"200", "400", "403", "501"} <= set(operation["responses"])
        assert {"201", "202"}.isdisjoint(operation["responses"])
        request = _component(schema, operation["requestBody"]["content"]["application/json"]["schema"])
        assert "namespace" not in request["properties"]
        response = _component(schema, _response_data(operation))
        result = _component(schema, response["properties"]["data"])
        assert {"ApiToolExecuteResult", "ToolSyncExecutionResult", "ToolAsyncExecutionResult"} <= {
            item["$ref"].rsplit("/", 1)[-1] for item in result["anyOf"]
        }

    request = _component(schema, execute["requestBody"]["content"]["application/json"]["schema"])
    assert {"scope_type", "scope_id", "record_history", "params"} <= set(request["properties"])
    assert "uid" not in request["properties"]
    debug_request = _component(schema, debug["requestBody"]["content"]["application/json"]["schema"])
    assert {"uid", "scene_id", "params", "config"} <= set(debug_request["properties"])
    assert {"scope_type", "scope_id"}.isdisjoint(debug_request["properties"])
    draft = _component(schema, debug_request["properties"]["config"])
    assert "ApiToolTrialConfigRequest" in {item["$ref"].rsplit("/", 1)[-1] for item in draft["anyOf"]}


def test_trial_poll_request_and_async_submit_message_have_explicit_schema(schema):
    components = schema["components"]["schemas"]
    trial = components["ApiToolDebugParamsRequest"]["properties"]["poll_params"]
    assert trial["type"] == "array"
    item = _component(schema, trial["items"])
    assert set(item["required"]) == {"position", "name", "value"}
    assert set(_component(schema, item["properties"]["position"])["enum"]) == {"path", "query", "body"}
    assert item["properties"]["name"]["minLength"] == 1
    assert not item["properties"]["value"].get("nullable", False)
    response = components["ToolAsyncExecutionResult"]
    assert "message" in response["required"]
    assert response["properties"]["message"]["type"] == "string"


def test_candidate_and_attachment_have_distinct_content_contracts(schema):
    paths = schema["paths"]
    catalog = paths[f"{TOOL_PATH}/data_sources/"]["get"]
    assert _response_data(catalog)["type"] == "array"
    assert {item["name"] for item in catalog["parameters"] if item["in"] == "query"} == {"scene_id"}
    candidate = paths[f"{TOOL_PATH}/data_sources/query/"]["post"]
    body = _component(schema, candidate["requestBody"]["content"]["application/json"]["schema"])
    assert {"scene_id", "scope_id", "scope_type", "data_source_uid", "uid", "raw_name"} <= set(body["properties"])
    assert body["properties"]["parent_values"]["type"] == "object"
    assert "parent_values" not in body["required"]
    assert set(_component(schema, _response_data(candidate))["properties"]) == {"items"}

    attachment = paths[f"{TOOL_PATH}/execution_attachments/{{attachment_id}}/"]["get"]
    response = attachment["responses"]["200"]
    assert response["content"] == {
        mime: {"schema": {"type": "string", "format": "binary"}}
        for mime in ("application/octet-stream", "application/pdf")
    }
    assert any(param["name"] == "export_format" for param in attachment["parameters"])
    assert "export_formats" in schema["components"]["schemas"]["ToolAttachmentMetadata"]["properties"]
    assert "Content-Disposition" in response["headers"]
    assert {"400", "403", "404", "500", "501"} <= set(attachment["responses"])
    assert "application/json" in attachment["responses"]["500"]["content"]
    errors = attachment["responses"]["501"]["content"]["application/json"]["schema"]
    assert {"result", "code", "data", "message", "request_id", "trace_id"} <= set(errors["required"])
    disposition = next(param for param in attachment["parameters"] if param["name"] == "disposition")
    assert disposition["schema"]["default"] == "attachment"
    assert "previewable" in disposition["description"]
    metadata = schema["components"]["schemas"]["ToolAttachmentMetadata"]["properties"]
    assert "CSV" in metadata["previewable"]["description"] and "PDF" in metadata["previewable"]["description"]


def test_web_and_mcp_share_platform_error_schema_with_specific_descriptions(schema):
    paths = schema["paths"]
    attachment = paths[f"{TOOL_PATH}/execution_attachments/{{attachment_id}}/"]["get"]
    candidate = paths[f"{TOOL_PATH}/data_sources/query/"]["post"]
    aggregate = paths["/api/v1/query/namespaces/{namespace}/mcp_user/logs/aggregate/"]["post"]
    envelope = attachment["responses"]["500"]["content"]["application/json"]["schema"]

    for operation, statuses in ((attachment, ("400", "403", "404", "501")), (candidate, ("400", "403", "404"))):
        for status in statuses:
            assert operation["responses"][status]["content"]["application/json"]["schema"] == envelope

    mcp = aggregate["responses"]["502"]["content"]["application/json"]["schema"]
    assert envelope["properties"]["code"]["description"] == "平台错误码"
    assert "2926006" in mcp["properties"]["code"]["description"]
    assert "suggested_interval" in mcp["properties"]["errors"]["description"]
    assert mcp["required"] == envelope["required"]
    assert "errors" not in envelope["required"]
    assert {
        name: {key: value for key, value in field.items() if key != "description"}
        for name, field in mcp["properties"].items()
    } == {
        name: {key: value for key, value in field.items() if key != "description"}
        for name, field in envelope["properties"].items()
    }


def test_builtin_candidate_dependencies_support_numbers_but_exclude_dynamic_select(schema):
    components = schema["components"]["schemas"]
    api_field = components["ApiDynamicSelectInputVariable"]["properties"]["field_category"]
    builtin_field = components["ToolDataSourceParameterOrigin"]["properties"]["field_category"]

    api_enum = _component(schema, api_field)
    assert "const" not in api_field and "const" not in api_enum
    assert api_enum["type"] == "string"
    assert api_enum["enum"] == ["dynamic_select"]
    assert "dynamic_select" not in _component(schema, builtin_field)["enum"]
    assert "number_input" in _component(schema, builtin_field)["enum"]
    assert "value_type" not in components["ToolDataSourceParameter"].get("required", [])
    assert {"person_select", "single_person_select"} <= set(_component(schema, builtin_field)["enum"])


def test_api_tool_configuration_components_are_valid_openapi_3_0(schema):
    components = schema["components"]["schemas"]
    assert "retryable_errors" not in components["ApiPollResponse"]["properties"]
    assert "非 2xx" in components["ApiPollResponse"]["properties"]["failure_values"]["description"]
    config_components = (
        "ApiDynamicSelectInputVariable",
        "ApiOutputConfiguration",
        "ApiPollResponse",
        "ApiPollingParameter",
        "ApiResultSchema",
        "ApiToolTrialConfigRequest",
        "ApiTrialOutputConfig",
        "ApiTrialPollingConfig",
    )
    validate_schema(
        {
            "openapi": schema["openapi"],
            "info": {"title": "API 工具配置", "version": "1"},
            "paths": {},
            "components": {"schemas": {name: components[name] for name in config_components}},
        }
    )


@pytest.mark.django_db
def test_missing_attachment_and_auth_errors_return_platform_json():
    path = f"/api/v1/namespaces/sample/tool/execution_attachments/{EXECUTION_ID}/"
    view = resolve(path)

    def request_attachment(authenticated):
        request = APIRequestFactory().get(path)
        if authenticated:
            force_authenticate(request, user=Mock(username="attachment-visitor", is_authenticated=True, is_active=True))
        response = view.func(request, **view.kwargs)
        response.render()
        return response.status_code, yaml.safe_load(response.content)

    code, body = request_attachment(authenticated=True)
    assert code == 404
    assert str(body["code"]) == "404"
    assert body["data"] is None
    assert body["result"] is False
    assert body["request_id"]
    assert "trace_id" in body

    code, body = request_attachment(authenticated=False)
    assert code == 403
    assert body["result"] is False


@pytest.mark.parametrize("accept", ["application/octet-stream", "image/png"])
def test_attachment_accept_keeps_file_and_error_media_types(accept):
    path = f"/api/v1/namespaces/sample/tool/execution_attachments/{EXECUTION_ID}/?disposition=inline"
    view = resolve(path.split("?")[0])
    user = Mock(username="attachment-visitor", is_authenticated=True, is_active=True)
    image = b"sample image bytes"
    attachment = Mock(storage_key="example", size_bytes=len(image), filename="report.png", content_type="image/png")

    def request_attachment(authenticated=True):
        request = APIRequestFactory().get(path, HTTP_ACCEPT=accept)
        if authenticated:
            force_authenticate(request, user=user)
        return view.func(request, **view.kwargs)

    with (
        patch.object(view.func.cls.resource_routes[0].resource_class, "execution_access") as access,
        patch("services.web.tool.execution_history.open_attachment", return_value=BytesIO(image)) as storage,
    ):
        access.return_value.get_attachment.return_value = attachment
        response = request_attachment()
        try:
            assert response.status_code == 200
            assert response["Content-Type"] == "image/png"
            assert response["Content-Disposition"] == 'inline; filename="report.png"'
            assert b"".join(response.streaming_content) == image
        finally:
            with patch("django.http.response.signals.request_finished.send"):
                response.close()

        storage.side_effect = ApiResultError(message="读取工具附件失败")
        response = request_attachment()
        response.render()
        assert response.status_code == 500
        assert response["Content-Type"].startswith("application/json")
        assert yaml.safe_load(response.content)["result"] is False

        access.return_value.get_attachment.side_effect = NotFound()
        response = request_attachment()
        response.render()
        assert response.status_code == 404
        assert response["Content-Type"].startswith("application/json")
        assert yaml.safe_load(response.content)["result"] is False

    response = request_attachment(authenticated=False)
    response.render()
    assert response.status_code == 403
    assert response["Content-Type"].startswith("application/json")
