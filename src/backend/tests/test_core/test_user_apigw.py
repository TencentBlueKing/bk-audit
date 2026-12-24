# -*- coding: utf-8 -*-
from types import SimpleNamespace
from unittest import mock

from apigw_manager.apigw.authentication import ApiGatewayJWTAppMiddleware
from django.test import RequestFactory, SimpleTestCase, override_settings

from core.exceptions import AppPermissionDenied
from core.permissions import APIGWPermission, UserAPIGWPermission
from core.view_sets import UserAPIGWViewSet


@override_settings(RUN_MODE="PRODUCT", BKPAAS_MULTI_TENANT_MODE=True, BK_TENANT_ID="tenant_a")
class TestAPIGWTenantPermission(SimpleTestCase):
    def request(self, tenant_mode, app_tenant, target_tenant, *, verified=True):
        headers = {"X-Bk-Tenant-Id": target_tenant} if target_tenant is not None else {}
        request = RequestFactory().get("/", headers=headers)
        request.app = ApiGatewayJWTAppMiddleware.App("synthetic_app", verified, tenant_mode, app_tenant)
        return request

    def test_single_tenant_app_must_match_target_and_instance(self):
        permission = APIGWPermission()
        self.assertTrue(permission.has_permission(self.request("single", "tenant_a", "tenant_a"), None))
        # 租户 ID 比对忽略首尾空白与大小写差异
        self.assertTrue(permission.has_permission(self.request("single", " Tenant_A ", " TENANT_A "), None))

        for app_tenant, target_tenant in (("tenant_b", "tenant_a"), ("tenant_b", "tenant_b"), ("", "tenant_a")):
            with self.subTest(app_tenant=app_tenant, target_tenant=target_tenant):
                with self.assertRaises(AppPermissionDenied):
                    permission.has_permission(self.request("single", app_tenant, target_tenant), None)

    def test_global_app_uses_explicit_target_not_registration_tenant(self):
        permission = APIGWPermission()
        for app_tenant in ("system", ""):
            with self.subTest(app_tenant=app_tenant):
                self.assertTrue(permission.has_permission(self.request("global", app_tenant, "tenant_a"), None))

        for target_tenant in ("tenant_b", None):
            with self.subTest(target_tenant=target_tenant):
                with self.assertRaises(AppPermissionDenied):
                    permission.has_permission(self.request("global", "system", target_tenant), None)

    def test_matching_header_does_not_replace_app_verification(self):
        with self.assertRaises(AppPermissionDenied):
            APIGWPermission().has_permission(self.request("global", "system", "tenant_a", verified=False), None)

    @override_settings(BKPAAS_MULTI_TENANT_MODE=False)
    def test_legacy_single_tenant_does_not_require_tenant_metadata(self):
        self.assertTrue(APIGWPermission().has_permission(self.request("", "", None), None))


class TestUserAPIGWPermission(SimpleTestCase):
    def test_allows_authenticated_user_after_apigw_validation(self):
        request = SimpleNamespace(user=SimpleNamespace(is_authenticated=True))

        with mock.patch("core.permissions.get_app_info") as get_app_info:
            self.assertTrue(UserAPIGWPermission().has_permission(request, SimpleNamespace()))

        get_app_info.assert_called_once_with(request)

    def test_rejects_anonymous_user_after_apigw_validation(self):
        request = SimpleNamespace(user=SimpleNamespace(is_authenticated=False))

        with mock.patch("core.permissions.get_app_info") as get_app_info:
            self.assertFalse(UserAPIGWPermission().has_permission(request, SimpleNamespace()))

        get_app_info.assert_called_once_with(request)


class TestUserAPIGWViewSet(SimpleTestCase):
    def test_keeps_default_authenticator_and_returns_user_permission(self):
        viewset = UserAPIGWViewSet()

        self.assertIsInstance(viewset.get_permissions()[0], UserAPIGWPermission)
        self.assertNotIn("get_authenticators", UserAPIGWViewSet.__dict__)
