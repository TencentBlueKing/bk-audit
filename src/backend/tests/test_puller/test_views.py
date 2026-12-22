import json
from unittest import mock

import pytest
from django.utils.translation import gettext
from rest_framework.test import APIRequestFactory

from apps.meta.models import GlobalMetaConfig
from apps.permission.handlers.permission import FetchInstancePermission
from services.puller.puller import views

USERNAME = "puller-test-user"
TOKEN = "puller-test-token"
REQUEST_SECRET = "synthetic-request-secret"
RESOURCE_SECRET = "synthetic-resource-data"


@pytest.fixture
def puller(settings, caplog):
    settings.FETCH_INSTANCE_USERNAME = USERNAME
    authorization = FetchInstancePermission.build_auth(USERNAME, TOKEN)
    caplog.set_level("INFO", logger=views.logger.name)
    with (
        mock.patch.object(GlobalMetaConfig, "get", return_value=TOKEN),
        mock.patch.object(views, "ResourceTypeFetchHandler") as resource_handler,
        mock.patch.object(views, "ActionFetchHandler") as action_handler,
        mock.patch.object(views.logger, "propagate", True),
    ):
        yield authorization, {"resource_type": resource_handler, "action": action_handler}


def post_resources(body, authorization):
    headers = {"HTTP_AUTHORIZATION": authorization} if authorization is not None else {}
    request = APIRequestFactory().post("/api/v1/resources/", body, format="json", **headers)
    response = views.ResourcesView.as_view()(request)
    response.render()
    return response.status_code, json.loads(response.content)


@pytest.mark.parametrize("resource_type", ["resource_type", "action"])
def test_fetch_instance_list(puller, caplog, resource_type):
    authorization, handlers = puller
    handler = handlers[resource_type]
    data = {
        "count": 230,
        "results": [{"id": "test-resource", "data": {"description": RESOURCE_SECRET}}],
    }
    handler.return_value.fetch_instance_list.return_value = data

    status, response = post_resources(
        {
            "method": "fetch_instance_list",
            "type": resource_type,
            "filter": {"start_time": "1700000000000", "end_time": "1700000060000"},
            "page": {"offset": "0", "limit": "100"},
            "secret": REQUEST_SECRET,
        },
        authorization,
    )

    assert status == 200
    assert response["result"] is True
    assert response["code"] == 0
    assert response["data"] == data
    handler.assert_called_once_with(1700000000000, 1700000060000, {"offset": 0, "limit": 100})
    handler.return_value.fetch_instance_list.assert_called_once_with()
    handler.get_schema.assert_not_called()
    assert [kind for kind, candidate in handlers.items() if candidate.mock_calls] == [resource_type]
    assert "count=230, returned=1" in caplog.text
    for secret in (TOKEN, authorization, REQUEST_SECRET, RESOURCE_SECRET, "test-resource"):
        assert secret not in caplog.text


@pytest.mark.parametrize("resource_type", ["resource_type", "action"])
def test_fetch_resource_type_schema(puller, caplog, resource_type):
    authorization, handlers = puller
    handler = handlers[resource_type]
    properties = {"name": {"type": "string", "description": RESOURCE_SECRET}}
    handler.get_schema.return_value = properties

    status, response = post_resources(
        {"method": "fetch_resource_type_schema", "type": resource_type, "secret": REQUEST_SECRET}, authorization
    )

    assert status == 200
    assert response["result"] is True
    assert response["code"] == 0
    assert response["data"] == {"type": "object", "properties": properties}
    handler.get_schema.assert_called_once_with()
    handler.assert_not_called()
    assert [kind for kind, candidate in handlers.items() if candidate.mock_calls] == [resource_type]
    assert "field_count=1" in caplog.text
    for secret in (TOKEN, authorization, REQUEST_SECRET, RESOURCE_SECRET):
        assert secret not in caplog.text


@pytest.mark.parametrize(
    "body, auth_mode, expected_status, error_field, error_message",
    [
        ({"method": "fetch_instance_list", "type": "action"}, "missing", 403, None, None),
        ({"method": "fetch_instance_list", "type": "action"}, "wrong", 403, None, None),
        ({"method": "unknown", "type": "action"}, "valid", 400, "method", "未实现方法"),
        ({"method": "get_data", "type": "action"}, "valid", 400, "method", "未实现方法"),
        ({"method": "get_schema", "type": "action"}, "valid", 400, "method", "未实现方法"),
        ({"method": "options", "type": "action"}, "valid", 400, "method", "未实现方法"),
        ({"method": "fetch_instance_list", "type": "unknown"}, "valid", 400, "type", "未实现类型"),
        ({"type": "action"}, "valid", 400, "method", None),
        ({"method": "fetch_instance_list"}, "valid", 400, "type", None),
        ({"method": "fetch_instance_list", "type": "action", "page": {"limit": "bad"}}, "valid", 400, "page", None),
        (
            {"method": "fetch_resource_type_schema", "type": "action", "filter": {"start_time": "bad"}},
            "valid",
            400,
            "filter",
            None,
        ),
    ],
)
def test_reject_invalid_request(puller, caplog, body, auth_mode, expected_status, error_field, error_message):
    authorization, handlers = puller
    token = {"valid": authorization, "missing": None, "wrong": "Basic synthetic-wrong-token"}[auth_mode]

    status, response = post_resources({**body, "secret": REQUEST_SECRET}, token)

    assert status == expected_status
    assert response["result"] is False
    assert response["code"] == expected_status
    assert response["data"] is None
    assert "errors" in response
    if error_field:
        assert error_field in response["errors"]
    if error_message:
        assert response["errors"][error_field] == [gettext(error_message)]
    assert not any(handler.mock_calls for handler in handlers.values())
    for secret in (TOKEN, authorization, REQUEST_SECRET, "synthetic-wrong-token"):
        assert secret not in caplog.text
