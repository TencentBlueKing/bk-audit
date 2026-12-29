import os
import runpy
from types import SimpleNamespace
from unittest.mock import patch

from django.conf import settings
from django.test import Client, SimpleTestCase, override_settings
from django.urls import include, path
from rest_framework.response import Response
from rest_framework.test import APIRequestFactory
from rest_framework.views import APIView

from core.csrf import (
    is_trusted_dev_origin,
    parse_trusted_dev_hosts,
    trusted_dev_origin_regexes,
)


class SessionPostView(APIView):
    def get(self, request):
        return Response({"ok": True})

    def post(self, request):
        return Response({"ok": True})


urlpatterns = [
    path("session-post/", SessionPostView.as_view()),
    path("", include("services.web.entry.urls")),
]

WEB_ORIGIN = "https://audit.example.com"
OTHER_ORIGIN = "https://other.example.com"
DEV_ORIGIN_REGEXES = trusted_dev_origin_regexes(("dev.audit.example.com",))


@override_settings(
    ROOT_URLCONF=__name__,
    SESSION_ENGINE="django.contrib.sessions.backends.signed_cookies",
    SESSION_COOKIE_DOMAIN=None,
    CSRF_TRUSTED_ORIGINS=[WEB_ORIGIN],
    MIDDLEWARE=tuple(
        middleware
        for middleware in settings.MIDDLEWARE
        if middleware.startswith(("django.contrib.sessions.", "apigw_manager.apigw."))
        or middleware.endswith(("CsrfViewMiddleware", "CSRFExemptMiddleware", "RequestProvider"))
        or middleware
        in ("django.contrib.auth.middleware.AuthenticationMiddleware", "corsheaders.middleware.CorsMiddleware")
    ),
)
class SessionCsrfTests(SimpleTestCase):
    def setUp(self):
        self.client = Client(enforce_csrf_checks=True)
        authenticated_user = SimpleNamespace(is_authenticated=True, is_active=True)
        user_patch = patch("django.contrib.auth.middleware.get_user", return_value=authenticated_user)
        user_patch.start()
        self.addCleanup(user_patch.stop)

    def get_token(self):
        with patch("services.web.entry.resources.EntryHandler.entry", return_value={"app_code": "audit"}):
            response = self.client.get("/", secure=True, HTTP_ORIGIN=WEB_ORIGIN)
        self.assertEqual(response.status_code, 200)
        self.assertIn("no-store", response.get("Cache-Control", ""))
        self.assertNotIn(settings.CSRF_COOKIE_NAME, response.cookies)
        return response.json()["data"]["csrf_token"]

    def test_session_post_accepts_token_from_initialization(self):
        token = self.get_token()
        response = self.client.post("/session-post/", secure=True, HTTP_ORIGIN=WEB_ORIGIN, HTTP_X_CSRFTOKEN=token)
        self.assertEqual(response.status_code, 200)

    def test_staging_and_production_keep_independent_sessions(self):
        prod = runpy.run_module("config.prod")
        stag = runpy.run_module("config.stag")
        self.assertEqual(prod["SESSION_COOKIE_NAME"], f"{prod['APP_CODE']}_sessionid")
        self.assertEqual(stag["SESSION_COOKIE_NAME"], f"{stag['APP_CODE']}_stag_sessionid")

        # 同一浏览器交叉访问两个环境，两个页面原有的 Token 都应继续有效。
        tokens = {}
        for config in (stag, prod):
            name = config["SESSION_COOKIE_NAME"]
            with self.settings(SESSION_COOKIE_NAME=name):
                tokens[name] = self.get_token()
                self.assertIn(name, self.client.cookies)
        for name, token in tokens.items():
            with self.settings(SESSION_COOKIE_NAME=name):
                response = self.client.post(
                    "/session-post/", secure=True, HTTP_ORIGIN=WEB_ORIGIN, HTTP_X_CSRFTOKEN=token
                )
                self.assertEqual(response.status_code, 200)

    def test_session_post_requires_a_token(self):
        self.assertEqual(self.client.post("/session-post/", secure=True, HTTP_ORIGIN=WEB_ORIGIN).status_code, 403)

    def test_session_post_requires_a_trusted_origin(self):
        token = self.get_token()
        response = self.client.post("/session-post/", secure=True, HTTP_ORIGIN=OTHER_ORIGIN, HTTP_X_CSRFTOKEN=token)
        self.assertEqual(response.status_code, 403)

    @override_settings(CORS_ALLOWED_ORIGIN_REGEXES=DEV_ORIGIN_REGEXES, CORS_ALLOW_CREDENTIALS=True)
    def test_dev_origin_preflight(self):
        origin = "https://dev.audit.example.com:49152"
        response = self.client.options(
            "/session-post/",
            secure=True,
            HTTP_ORIGIN=origin,
            HTTP_ACCESS_CONTROL_REQUEST_METHOD="POST",
            HTTP_ACCESS_CONTROL_REQUEST_HEADERS="x-csrftoken",
        )
        self.assertEqual(response["Access-Control-Allow-Origin"], origin)
        self.assertEqual(response["Access-Control-Allow-Credentials"], "true")
        self.assertIn("x-csrftoken", response["Access-Control-Allow-Headers"])

    @override_settings(TRUSTED_DEV_ORIGIN_REGEXES=DEV_ORIGIN_REGEXES)
    def test_session_post_accepts_configured_dev_host_on_dynamic_port(self):
        token = self.get_token()
        response = self.client.post(
            "/session-post/",
            secure=True,
            HTTP_ORIGIN="https://dev.audit.example.com:49152",
            HTTP_X_CSRFTOKEN=token,
        )
        self.assertEqual(response.status_code, 200)

    @override_settings(TRUSTED_DEV_ORIGIN_REGEXES=DEV_ORIGIN_REGEXES)
    def test_session_post_still_requires_a_token_for_dev_host(self):
        response = self.client.post(
            "/session-post/",
            secure=True,
            HTTP_ORIGIN="https://dev.audit.example.com:49152",
        )
        self.assertEqual(response.status_code, 403)

    @override_settings(TRUSTED_DEV_ORIGIN_REGEXES=DEV_ORIGIN_REGEXES)
    def test_session_post_rejects_dev_host_suffix_and_http(self):
        token = self.get_token()
        for origin in (
            "https://dev.audit.example.com.attacker.example:49152",
            "http://dev.audit.example.com:49152",
        ):
            with self.subTest(origin=origin):
                response = self.client.post(
                    "/session-post/",
                    secure=True,
                    HTTP_ORIGIN=origin,
                    HTTP_X_CSRFTOKEN=token,
                )
                self.assertEqual(response.status_code, 403)

    def test_authenticated_gateway_post_still_works_without_token(self):
        verified_jwt = SimpleNamespace(payload={"app": {"bk_app_code": "test-app", "verified": True}})
        with patch("apigw_manager.apigw.providers.DefaultJWTProvider.provide", return_value=verified_jwt):
            response = self.client.post("/session-post/", secure=True, HTTP_ORIGIN=WEB_ORIGIN)
        self.assertEqual(response.status_code, 200)

    def test_safe_drf_request_without_session_middleware(self):
        request = APIRequestFactory(enforce_csrf_checks=True).get("/session-post/")
        request.user = SimpleNamespace(is_authenticated=True, is_active=True)
        response = SessionPostView.as_view()(request)
        self.assertEqual(response.status_code, 200)


class ProductionCorsTests(SimpleTestCase):
    def test_production_uses_the_environment_allowlist(self):
        with patch.dict(os.environ, {"BKAPP_CORS_ALLOWED_ORIGINS": WEB_ORIGIN}):
            config = runpy.run_module("config.prod")

        self.assertEqual(config.get("CORS_ALLOWED_ORIGINS"), [WEB_ORIGIN])
        self.assertFalse(config.get("CORS_ALLOW_ALL_ORIGINS", False))
        self.assertFalse(config.get("CORS_ORIGIN_ALLOW_ALL", False))
        self.assertTrue(config["CORS_ALLOW_CREDENTIALS"])


class TrustedDevOriginTests(SimpleTestCase):
    def test_empty_configuration_adds_no_origins(self):
        self.assertEqual(trusted_dev_origin_regexes(parse_trusted_dev_hosts("")), ())

    def test_exact_https_host_accepts_valid_dynamic_ports(self):
        regexes = trusted_dev_origin_regexes(parse_trusted_dev_hosts("dev.audit.example.com"))

        for origin in (
            "https://dev.audit.example.com",
            "https://dev.audit.example.com:1",
            "https://dev.audit.example.com:65535",
        ):
            with self.subTest(origin=origin):
                self.assertTrue(is_trusted_dev_origin(origin, regexes))

    def test_origin_rejects_wrong_scheme_host_and_invalid_port(self):
        regexes = trusted_dev_origin_regexes(parse_trusted_dev_hosts("dev.audit.example.com"))

        for origin in (
            "http://dev.audit.example.com:8080",
            "https://dev.audit.example.com.evil.example:8080",
            "https://dev.audit.example.com:0",
            "https://dev.audit.example.com:65536",
            "https://dev.audit.example.com:8080/path",
        ):
            with self.subTest(origin=origin):
                self.assertFalse(is_trusted_dev_origin(origin, regexes))

    def test_host_configuration_rejects_wildcards_and_ip_addresses(self):
        for value in ("*.audit.example.com", "127.0.0.1"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                parse_trusted_dev_hosts(value)
