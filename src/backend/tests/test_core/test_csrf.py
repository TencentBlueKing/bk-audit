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
        or middleware == "django.contrib.auth.middleware.AuthenticationMiddleware"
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

    def test_session_post_requires_a_token(self):
        self.assertEqual(self.client.post("/session-post/", secure=True, HTTP_ORIGIN=WEB_ORIGIN).status_code, 403)

    def test_session_post_requires_a_trusted_origin(self):
        token = self.get_token()
        response = self.client.post("/session-post/", secure=True, HTTP_ORIGIN=OTHER_ORIGIN, HTTP_X_CSRFTOKEN=token)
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
