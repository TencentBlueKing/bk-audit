# -*- coding: utf-8 -*-
import importlib
import json
from unittest import mock

from bk_resource.exceptions import APIRequestError, ValidateException
from blueapps.utils.local import request_local
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.test import RequestFactory, SimpleTestCase, override_settings
from requests.exceptions import HTTPError

from api.bk_iam_v4.default import (
    AddAuthorizationResource,
    BatchCreateRoleResource,
    DeleteRoleResource,
    DirectAuthByActionsResource,
    DirectAuthByResourcesResource,
    DirectAuthResource,
    GeneratePermApplyUrlResource,
    ListAuthorizationSubjectResource,
    ListAuthorizedResourceResource,
    ListSystemResource,
    RetrieveSystemResource,
    RevokeAuthorizationResource,
)


def _mock_response(data):
    response = mock.MagicMock()
    response.json.return_value = {"data": data, "request_id": "request-id"}
    response.raise_for_status.return_value = None
    response.request.url = "http://bkiam.test"
    return response


@override_settings(
    APP_CODE="audit",
    SECRET_KEY="test-secret",
    BK_TENANT_ID="tenant-a",
    BK_RESOURCE={
        "PLATFORM_AUTH_ENABLED": True,
        "PLATFORM_AUTH_ACCESS_USERNAME": "platform",
        "PLATFORM_AUTH_ACCESS_TOKEN": "test-token",
    },
)
class TestIAMV4GatewayIdentity(SimpleTestCase):
    @mock.patch("sys.argv", ["manage.py", "deploy_check"])
    def test_list_systems_background_identity(self):
        for multi_tenant in (True, False):
            with self.subTest(multi_tenant=multi_tenant), self.settings(BKPAAS_MULTI_TENANT_MODE=multi_tenant):
                resource = ListSystemResource()
                resource.session.request = mock.Mock(return_value=_mock_response({"count": 0, "results": []}))
                self.assertEqual(resource.fetch_all(), [])
                headers = resource.session.request.call_args.kwargs["headers"]
                expected = {"bk_app_code": "audit", "bk_app_secret": "test-secret"}
                if multi_tenant:
                    self.assertEqual(headers["X-Bk-Tenant-Id"], "tenant-a")
                    self.assertNotIn("cookie", headers)
                else:
                    expected.update(bk_username="platform", access_token="test-token")
                    self.assertNotIn("X-Bk-Tenant-Id", headers)
                self.assertEqual(json.loads(headers["x-bkapi-authorization"]), expected)

    @override_settings(BKPAAS_MULTI_TENANT_MODE=True)
    def test_operator_is_not_gateway_identity(self):
        headers = ListAuthorizationSubjectResource().build_header({"operator": "operator_user", "_is_backend": True})
        self.assertEqual(headers["X-Bkiam-Operator"], "operator_user")
        self.assertEqual(
            json.loads(headers["x-bkapi-authorization"]), {"bk_app_code": "audit", "bk_app_secret": "test-secret"}
        )


class TestIAMV4AuthResources(SimpleTestCase):
    @override_settings(BKPAAS_MULTI_TENANT_MODE=True, APP_CODE="audit", SECRET_KEY="test-secret")
    @mock.patch("bk_resource.contrib.bk_api.is_backend", return_value=False)
    def test_direct_auth_uses_system_path_and_body(self, _mock_backend):
        request = RequestFactory().get("/")
        request.COOKIES = {"bk_token": "user-token"}
        self.enterContext(mock.patch.object(request_local, "request", request, create=True))
        resource = DirectAuthResource()
        resource.session.request = mock.Mock(return_value=_mock_response({"allowed": True}))

        result = resource.request(
            {
                "system_id": "bk-audit",
                "subject": {"type": "user", "id": "admin"},
                "action_id": "manage_platform",
                "resource": {"type": "scene", "id": "scene-1"},
            }
        )

        self.assertEqual(result, {"allowed": True})
        kwargs = resource.session.request.call_args.kwargs
        self.assertEqual(kwargs["method"], "POST")
        self.assertNotIn("cookie", kwargs["headers"])
        self.assertEqual(
            json.loads(kwargs["headers"]["x-bkapi-authorization"]),
            {"bk_app_code": "audit", "bk_app_secret": "test-secret"},
        )
        self.assertTrue(kwargs["url"].endswith("/api/v1/open/rbac/authorization/systems/bk-audit/auth/"))
        self.assertNotIn("system_id", kwargs["json"])
        self.assertEqual(kwargs["json"]["subject"], {"type": "user", "id": "admin"})
        self.assertEqual(kwargs["json"]["action_id"], "manage_platform")
        self.assertEqual(kwargs["json"]["resource"], {"type": "scene", "id": "scene-1"})

    @mock.patch("api.bk_iam_v4.default.IAMV4BaseResource.build_header", return_value={})
    def test_error_response_keeps_iam_v4_error_message(self, _mock_build_header):
        resource = DirectAuthResource()
        response = mock.MagicMock(status_code=400)
        response.json.return_value = {"error": {"code": "INVALID_REQUEST", "message": "action not found"}}
        response.raise_for_status.side_effect = HTTPError(response=response)
        response.request.url = "http://bkiam.test"
        resource.session.request = mock.Mock(return_value=response)

        with self.assertRaises(APIRequestError) as ctx:
            resource.request(
                {
                    "system_id": "bk-audit",
                    "subject": {"type": "user", "id": "admin"},
                    "action_id": "unknown_action",
                }
            )

        self.assertEqual(ctx.exception.data["code"], "INVALID_REQUEST")
        self.assertEqual(ctx.exception.data["message"], "action not found")

    @mock.patch("api.bk_iam_v4.default.IAMV4BaseResource.build_header", return_value={})
    def test_direct_auth_by_actions_uses_action_ids_body(self, _mock_build_header):
        resource = DirectAuthByActionsResource()
        resource.session.request = mock.Mock(
            return_value=_mock_response([{"action_id": "view_scene", "allowed": True}])
        )

        resource.request(
            {
                "system_id": "bk-audit",
                "subject": {"type": "user", "id": "admin"},
                "action_ids": ["view_scene", "manage_scene"],
                "resource": {"type": "scene", "id": "scene-1"},
            }
        )

        kwargs = resource.session.request.call_args.kwargs
        self.assertTrue(kwargs["url"].endswith("/api/v1/open/rbac/authorization/systems/bk-audit/auth-by-actions/"))
        self.assertNotIn("system_id", kwargs["json"])
        self.assertEqual(kwargs["json"]["action_ids"], ["view_scene", "manage_scene"])

    @mock.patch("api.bk_iam_v4.default.IAMV4BaseResource.build_header", return_value={})
    def test_direct_auth_by_resources_uses_resources_body(self, _mock_build_header):
        resource = DirectAuthByResourcesResource()
        resource.session.request = mock.Mock(return_value=_mock_response([{"resource_id": "scene-1", "allowed": True}]))

        resource.request(
            {
                "system_id": "bk-audit",
                "subject": {"type": "user", "id": "admin"},
                "action_id": "view_scene",
                "resources": [{"type": "scene", "id": "scene-1"}],
            }
        )

        kwargs = resource.session.request.call_args.kwargs
        self.assertTrue(kwargs["url"].endswith("/api/v1/open/rbac/authorization/systems/bk-audit/auth-by-resources/"))
        self.assertNotIn("system_id", kwargs["json"])
        self.assertEqual(kwargs["json"]["resources"], [{"type": "scene", "id": "scene-1"}])

    @mock.patch("api.bk_iam_v4.default.IAMV4BaseResource.build_header", return_value={})
    def test_direct_auth_by_resources_keeps_auth_attributes(self, _mock_build_header):
        resource = DirectAuthByResourcesResource()
        resource.session.request = mock.Mock(
            return_value=_mock_response([{"resource_id": "notice-1", "allowed": True}])
        )

        resource.request(
            {
                "system_id": "bk-audit",
                "subject": {"type": "user", "id": "admin"},
                "action_id": "delete_notice_group_v2",
                "resources": [
                    {
                        "type": "notice_group",
                        "id": "notice-1",
                        "attributes": {"_bk_iam_path_": "/scene,scene-1/"},
                    }
                ],
            }
        )

        kwargs = resource.session.request.call_args.kwargs
        self.assertEqual(
            kwargs["json"]["resources"],
            [
                {
                    "type": "notice_group",
                    "id": "notice-1",
                    "attributes": {"_bk_iam_path_": "/scene,scene-1/"},
                }
            ],
        )

    @mock.patch("api.bk_iam_v4.default.IAMV4BaseResource.build_header", return_value={})
    def test_list_authorized_resource_uses_relation_endpoint(self, _mock_build_header):
        resource = ListAuthorizedResourceResource()
        resource.session.request = mock.Mock(return_value=_mock_response([{"type": "scene", "ids": ["scene-1"]}]))

        result = resource.request(
            {
                "system_id": "bk-audit",
                "subject": {"type": "user", "id": "admin"},
                "action_id": "view_scene",
            }
        )

        self.assertEqual(result, [{"type": "scene", "ids": ["scene-1"]}])
        kwargs = resource.session.request.call_args.kwargs
        self.assertTrue(
            kwargs["url"].endswith("/api/v1/open/rbac/authorization/systems/bk-audit/relation/authorized-resources/")
        )
        self.assertNotIn("system_id", kwargs["json"])


class TestIAMV4RoleResources(SimpleTestCase):
    @mock.patch("api.bk_iam_v4.default.IAMV4BaseResource.build_header", return_value={})
    def test_batch_create_role_posts_roles(self, _mock_build_header):
        resource = BatchCreateRoleResource()
        resource.session.request = mock.Mock(return_value=_mock_response(["scene_admin"]))

        resource.request(
            {
                "system_id": "bk-audit",
                "roles": [
                    {
                        "id": "scene_admin",
                        "name": "场景管理员",
                        "actions": [{"id": "view_scene", "resource_type_id": "scene"}],
                    }
                ],
            }
        )

        kwargs = resource.session.request.call_args.kwargs
        self.assertTrue(kwargs["url"].endswith("/api/v1/open/rbac/model/systems/bk-audit/roles/"))
        self.assertEqual(kwargs["json"][0]["id"], "scene_admin")
        self.assertEqual(kwargs["json"][0]["actions"], [{"id": "view_scene", "resource_type_id": "scene"}])

    @mock.patch("api.bk_iam_v4.default.IAMV4BaseResource.build_header", return_value={})
    def test_delete_role_returns_none_on_no_content(self, _mock_build_header):
        resource = DeleteRoleResource()
        response = mock.MagicMock(status_code=204, content=b"")
        response.json.side_effect = ValueError("empty")
        response.raise_for_status.return_value = None
        response.request.url = "http://bkiam.test"
        resource.session.request = mock.Mock(return_value=response)

        result = resource.request({"system_id": "bk-audit", "role_id": "scene_admin"})

        self.assertIsNone(result)
        kwargs = resource.session.request.call_args.kwargs
        self.assertEqual(kwargs["method"], "DELETE")
        self.assertTrue(kwargs["url"].endswith("/api/v1/open/rbac/model/systems/bk-audit/roles/scene_admin/"))
        self.assertEqual(kwargs["json"], {})

    @mock.patch("api.bk_iam_v4.default.IAMV4BaseResource.build_header", return_value={})
    def test_add_authorization_posts_role_authorizations(self, _mock_build_header):
        resource = AddAuthorizationResource()
        resource.session.request = mock.Mock(return_value=_mock_response(None))

        resource.request(
            {
                "system_id": "bk-audit",
                "operator": "operator_user",
                "authorizations": [
                    {
                        "role_id": "scene_admin",
                        "related_resource_type_id": "scene",
                        "subject": {"type": "user", "id": "admin"},
                        "resources": [{"type": "scene", "id": "scene-1"}],
                        "expired_at": 4102444800,
                    }
                ],
            }
        )

        kwargs = resource.session.request.call_args.kwargs
        self.assertTrue(kwargs["url"].endswith("/api/v1/open/rbac/mgmt/systems/bk-audit/authorizations/"))
        self.assertNotIn("system_id", kwargs["json"][0])
        self.assertNotIn("operator", kwargs["json"][0])
        self.assertEqual(kwargs["json"][0]["role_id"], "scene_admin")

    @mock.patch("api.bk_iam_v4.default.IAMV4BaseResource.build_header", return_value={})
    def test_add_authorization_drops_auth_and_apply_resource_fields(self, _mock_build_header):
        resource = AddAuthorizationResource()
        resource.session.request = mock.Mock(return_value=_mock_response(None))

        resource.request(
            {
                "system_id": "bk-audit",
                "operator": "operator_user",
                "authorizations": [
                    {
                        "role_id": "scene_admin",
                        "related_resource_type_id": "notice_group",
                        "subject": {"type": "user", "id": "admin"},
                        "resources": [
                            {
                                "type": "notice_group",
                                "id": "notice-1",
                                "attributes": {"_bk_iam_path_": "/scene,scene-1/"},
                                "ancestors": [{"type": "scene", "id": "scene-1"}],
                            }
                        ],
                        "expired_at": 4102444800,
                    }
                ],
            }
        )

        kwargs = resource.session.request.call_args.kwargs
        self.assertEqual(kwargs["json"][0]["resources"], [{"type": "notice_group", "id": "notice-1"}])

    @mock.patch("core.tenant.bk_resource_settings.PLATFORM_AUTH_ACCESS_USERNAME", "system_operator")
    def test_add_authorization_uses_default_operator_header(self):
        resource = AddAuthorizationResource()

        headers = resource.build_header({})

        self.assertEqual(headers["X-Bkiam-Operator"], "system_operator")

    def test_add_authorization_uses_request_operator_header(self):
        resource = AddAuthorizationResource()

        headers = resource.build_header({"operator": "operator_user"})

        self.assertEqual(headers["X-Bkiam-Operator"], "operator_user")

    @mock.patch("api.bk_iam_v4.default.IAMV4BaseResource.build_header", return_value={})
    def test_revoke_authorization_deletes_role_authorizations(self, _mock_build_header):
        resource = RevokeAuthorizationResource()
        response = mock.MagicMock(status_code=204, content=b"")
        response.json.side_effect = ValueError("empty")
        response.raise_for_status.return_value = None
        response.request.url = "http://bkiam.test"
        resource.session.request = mock.Mock(return_value=response)

        result = resource.request(
            {
                "system_id": "bk-audit",
                "authorizations": [
                    {
                        "role_id": "scene_admin",
                        "related_resource_type_id": "scene",
                        "subject": {"type": "user", "id": "admin"},
                        "resources": [{"type": "scene", "id": "scene-1"}],
                    }
                ],
            }
        )

        self.assertIsNone(result)
        kwargs = resource.session.request.call_args.kwargs
        self.assertEqual(kwargs["method"], "DELETE")
        self.assertTrue(kwargs["url"].endswith("/api/v1/open/rbac/mgmt/systems/bk-audit/authorizations/"))
        self.assertNotIn("system_id", kwargs["json"][0])
        self.assertEqual(kwargs["json"][0]["role_id"], "scene_admin")

    @mock.patch("api.bk_iam_v4.default.IAMV4BaseResource.build_header", return_value={})
    def test_revoke_authorization_drops_auth_and_apply_resource_fields(self, _mock_build_header):
        resource = RevokeAuthorizationResource()
        response = mock.MagicMock(status_code=204, content=b"")
        response.json.side_effect = ValueError("empty")
        response.raise_for_status.return_value = None
        response.request.url = "http://bkiam.test"
        resource.session.request = mock.Mock(return_value=response)

        resource.request(
            {
                "system_id": "bk-audit",
                "authorizations": [
                    {
                        "role_id": "scene_admin",
                        "related_resource_type_id": "notice_group",
                        "subject": {"type": "user", "id": "admin"},
                        "resources": [
                            {
                                "type": "notice_group",
                                "id": "notice-1",
                                "attributes": {"_bk_iam_path_": "/scene,scene-1/"},
                                "ancestors": [{"type": "scene", "id": "scene-1"}],
                            }
                        ],
                    }
                ],
            }
        )

        kwargs = resource.session.request.call_args.kwargs
        self.assertEqual(kwargs["json"][0]["resources"], [{"type": "notice_group", "id": "notice-1"}])

    def test_add_authorization_validates_required_authorizations(self):
        resource = AddAuthorizationResource()

        with self.assertRaises(ValidateException):
            resource.request({"system_id": "bk-audit", "role_id": "scene_admin"})

    @mock.patch("core.tenant.bk_resource_settings.PLATFORM_AUTH_ACCESS_USERNAME", "system_operator")
    def test_revoke_authorization_uses_default_operator_header(self):
        resource = RevokeAuthorizationResource()

        headers = resource.build_header({})

        self.assertEqual(headers["X-Bkiam-Operator"], "system_operator")

    def test_revoke_authorization_uses_request_operator_header(self):
        resource = RevokeAuthorizationResource()

        headers = resource.build_header({"operator": "operator_user"})

        self.assertEqual(headers["X-Bkiam-Operator"], "operator_user")

    @mock.patch("api.bk_iam_v4.default.IAMV4BaseResource.build_header", return_value={})
    def test_list_authorization_subject_posts_query(self, _mock_build_header):
        resource = ListAuthorizationSubjectResource()
        resource.session.request = mock.Mock(
            return_value=_mock_response({"results": [{"type": "user", "id": "admin"}]})
        )

        resource.request(
            {
                "system_id": "bk-audit",
                "role_id": "scene_admin",
                "related_resource_type_id": "scene",
                "resource": {"type": "scene", "id": "scene-1"},
                "page": 1,
                "page_size": 100,
            }
        )

        kwargs = resource.session.request.call_args.kwargs
        self.assertTrue(kwargs["url"].endswith("/api/v1/open/rbac/mgmt/systems/bk-audit/authorizations/query-subject/"))
        self.assertNotIn("system_id", kwargs["json"])
        self.assertEqual(kwargs["json"]["role_id"], "scene_admin")

    @mock.patch("api.bk_iam_v4.default.IAMV4BaseResource.build_header", return_value={})
    def test_list_authorization_subject_drops_auth_and_apply_resource_fields(self, _mock_build_header):
        resource = ListAuthorizationSubjectResource()
        resource.session.request = mock.Mock(return_value=_mock_response({"results": []}))

        resource.request(
            {
                "system_id": "bk-audit",
                "role_id": "scene_admin",
                "related_resource_type_id": "notice_group",
                "resource": {
                    "type": "notice_group",
                    "id": "notice-1",
                    "attributes": {"_bk_iam_path_": "/scene,scene-1/"},
                    "ancestors": [{"type": "scene", "id": "scene-1"}],
                },
                "page": 1,
                "page_size": 100,
            }
        )

        kwargs = resource.session.request.call_args.kwargs
        self.assertEqual(kwargs["json"]["resource"], {"type": "notice_group", "id": "notice-1"})

    def test_list_authorization_subject_strips_operator_from_body(self):
        resource = ListAuthorizationSubjectResource()
        resource.session.request = mock.Mock(return_value=_mock_response({"results": []}))

        resource.request(
            {
                "system_id": "bk-audit",
                "operator": "operator_user",
                "role_id": "scene_admin",
                "page": 1,
                "page_size": 100,
            }
        )

        kwargs = resource.session.request.call_args.kwargs
        self.assertEqual(kwargs["headers"]["X-Bkiam-Operator"], "operator_user")
        self.assertNotIn("operator", kwargs["json"])

    @mock.patch("core.tenant.bk_resource_settings.PLATFORM_AUTH_ACCESS_USERNAME", "system_operator")
    def test_list_authorization_subject_uses_default_operator_header(self):
        resource = ListAuthorizationSubjectResource()

        headers = resource.build_header({})

        self.assertEqual(headers["X-Bkiam-Operator"], "system_operator")

    def test_list_authorization_subject_uses_request_operator_header(self):
        resource = ListAuthorizationSubjectResource()

        headers = resource.build_header({"operator": "operator_user"})

        self.assertEqual(headers["X-Bkiam-Operator"], "operator_user")


class TestIAMV4ApplyResource(SimpleTestCase):
    @mock.patch("api.bk_iam_v4.default.IAMV4BaseResource.build_header", return_value={})
    def test_generate_perm_apply_url_posts_body_without_system_path(self, _mock_build_header):
        resource = GeneratePermApplyUrlResource()
        resource.session.request = mock.Mock(return_value=_mock_response({"url": "https://iam.example/apply"}))

        result = resource.request(
            {
                "system_id": "bk-audit",
                "permissions": [
                    {
                        "action_id": "view_scene",
                        "resources": [{"type": "scene", "id": "scene-1"}],
                    }
                ],
            }
        )

        self.assertEqual(result, {"url": "https://iam.example/apply"})
        kwargs = resource.session.request.call_args.kwargs
        self.assertTrue(kwargs["url"].endswith("/api/v1/open/application/permission-apply-urls/"))
        self.assertEqual(kwargs["json"]["system_id"], "bk-audit")
        self.assertEqual(kwargs["json"]["permissions"][0]["action_id"], "view_scene")

    @mock.patch("api.bk_iam_v4.default.IAMV4BaseResource.build_header", return_value={})
    def test_generate_perm_apply_url_keeps_ancestors_and_drops_auth_attributes(self, _mock_build_header):
        resource = GeneratePermApplyUrlResource()
        resource.session.request = mock.Mock(return_value=_mock_response({"url": "https://iam.example/apply"}))

        resource.request(
            {
                "system_id": "bk-audit",
                "permissions": [
                    {
                        "action_id": "delete_notice_group_v2",
                        "resources": [
                            {
                                "type": "notice_group",
                                "id": "notice-1",
                                "attributes": {"_bk_iam_path_": "/scene,scene-1/"},
                                "ancestors": [{"type": "scene", "id": "scene-1"}],
                            }
                        ],
                    }
                ],
            }
        )

        kwargs = resource.session.request.call_args.kwargs
        self.assertEqual(
            kwargs["json"]["permissions"][0]["resources"],
            [{"type": "notice_group", "id": "notice-1", "ancestors": [{"type": "scene", "id": "scene-1"}]}],
        )


class TestIAMV4SystemResources(SimpleTestCase):
    def test_retrieve_system_uses_rabc_path(self):
        resource = RetrieveSystemResource()

        url = resource.build_url({"system_id": "bk-audit"})

        self.assertTrue(url.endswith("/api/v1/open/rabc/share/model/systems/bk-audit/"))

    def test_retrieve_system_accepts_fields_query(self):
        resource = RetrieveSystemResource()
        resource.session.request = mock.Mock(return_value=_mock_response({"system_info": {"id": "bk-audit"}}))

        resource.request({"system_id": "bk-audit", "fields": "system_info"})

        kwargs = resource.session.request.call_args.kwargs
        self.assertEqual(kwargs["params"]["fields"], "system_info")


class TestIAMV4Endpoint(SimpleTestCase):
    def test_multi_tenant_resolves_configured_domain(self):
        import api.domains as domains

        try:
            with self.settings(
                BKPAAS_MULTI_TENANT_MODE=True,
                IAM_PERMISSION_BACKEND="v4",
                BK_IAM_V4_API_URL="https://iam.example.test/dev/",
            ):
                importlib.reload(domains)
                self.assertEqual(domains.BK_IAM_V4_API_URL, "https://iam.example.test/dev")
        finally:
            importlib.reload(domains)

    def test_multi_tenant_default_domain_is_prod(self):
        import api.domains as domains

        try:
            with self.settings(BKPAAS_MULTI_TENANT_MODE=True, BK_IAM_V4_API_URL=""):
                importlib.reload(domains)
                self.assertTrue(domains.BK_IAM_V4_API_URL.endswith("/prod"))
        finally:
            importlib.reload(domains)

    def test_default_endpoint_uses_stage_gateway(self):
        import api.domains as domains

        try:
            with mock.patch.object(settings, "BK_IAM_V4_API_URL", ""):
                importlib.reload(domains)
                self.assertTrue(domains.BK_IAM_V4_API_URL.endswith("/stage"))
        finally:
            importlib.reload(domains)

    def test_v4_rejects_invalid_explicit_gateway_during_endpoint_resolution(self):
        import api.domains as domains

        try:
            for url in ("http://iam.example.test/dev", "https://fake-user:fake-password@iam.example.test/dev"):
                with self.subTest(url=url), self.settings(IAM_PERMISSION_BACKEND="v4", BK_IAM_V4_API_URL=url):
                    with self.assertRaisesRegex(ImproperlyConfigured, "BKAPP_BK_IAM_V4_API_URL") as error:
                        importlib.reload(domains)
                    self.assertNotIn("fake-password", str(error.exception))
        finally:
            importlib.reload(domains)

    def test_v4_rejects_invalid_default_gateway_during_endpoint_resolution(self):
        import api.domains as domains

        try:
            with (
                self.settings(IAM_PERMISSION_BACKEND="v4", BK_IAM_V4_API_URL=""),
                mock.patch("api.utils.APIGW_URL_FORMAT", "http://gateway.example.test/{api_name}/{stage}"),
                self.assertRaisesRegex(ImproperlyConfigured, "BKAPP_BK_IAM_V4_API_URL"),
            ):
                importlib.reload(domains)
        finally:
            importlib.reload(domains)

    def test_v3_does_not_validate_unused_v4_override(self):
        import api.domains as domains

        try:
            with self.settings(IAM_PERMISSION_BACKEND="v3", BK_IAM_V4_API_URL="http://iam.example.test/dev"):
                importlib.reload(domains)
                self.assertEqual(domains.BK_IAM_V4_API_URL, "http://iam.example.test/dev")
        finally:
            importlib.reload(domains)
