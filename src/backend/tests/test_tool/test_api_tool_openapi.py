# -*- coding: utf-8 -*-

from unittest.mock import Mock

import pytest
import yaml
from django.urls import resolve
from drf_spectacular.validation import validate_schema
from rest_framework.test import APIRequestFactory, force_authenticate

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
    assert {"uid", "scope_type", "scope_id", "params", "config"} <= set(debug_request["properties"])
    draft = _component(schema, debug_request["properties"]["config"])
    assert "ApiToolTrialConfigRequest" in {item["$ref"].rsplit("/", 1)[-1] for item in draft["anyOf"]}


def test_candidate_and_attachment_have_distinct_content_contracts(schema):
    paths = schema["paths"]
    catalog = paths[f"{TOOL_PATH}/data_sources/"]["get"]
    assert _response_data(catalog)["type"] == "array"
    candidate = paths[f"{TOOL_PATH}/data_sources/query/"]["post"]
    assert set(_component(schema, _response_data(candidate))["properties"]) == {"items"}

    attachment = paths[f"{TOOL_PATH}/execution_attachments/{{attachment_id}}/"]["get"]
    response = attachment["responses"]["200"]
    assert response["content"] == {"application/octet-stream": {"schema": {"type": "string", "format": "binary"}}}
    assert "Content-Disposition" in response["headers"]
    assert {"400", "403", "404", "501"} <= set(attachment["responses"])
    errors = attachment["responses"]["501"]["content"]["application/json"]["schema"]
    assert {"result", "code", "data", "message", "request_id", "trace_id"} <= set(errors["required"])
    disposition = next(param for param in attachment["parameters"] if param["name"] == "disposition")
    assert disposition["schema"]["default"] == "attachment"


def test_api_dynamic_select_is_not_a_builtin_candidate_dependency(schema):
    components = schema["components"]["schemas"]
    api_field = components["ApiDynamicSelectInputVariable"]["properties"]["field_category"]
    builtin_field = components["ToolDataSourceParameterOrigin"]["properties"]["field_category"]

    api_enum = _component(schema, api_field)
    assert "const" not in api_field and "const" not in api_enum
    assert api_enum["type"] == "string"
    assert api_enum["enum"] == ["dynamic_select"]
    assert "dynamic_select" not in _component(schema, builtin_field)["enum"]


def test_api_tool_configuration_components_are_valid_openapi_3_0(schema):
    components = schema["components"]["schemas"]
    config_components = (
        "ApiDynamicSelectInputVariable",
        "ApiOutputConfiguration",
        "ApiPollResponse",
        "ApiPollRetryableError",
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
