from django.conf import settings
from rest_framework import exceptions
from rest_framework.authentication import CSRFCheck
from rest_framework.authentication import (
    SessionAuthentication as DRFSessionAuthentication,
)

from core.csrf import is_trusted_dev_origin


class SessionAuthentication(DRFSessionAuthentication):
    def enforce_csrf(self, request):
        """Preserve DRF behavior for safe or exempt requests handled without middleware."""
        if not hasattr(request, "session") and (
            request.method in ("GET", "HEAD", "OPTIONS", "TRACE")
            or getattr(request, "_dont_enforce_csrf_checks", False)
        ):
            return
        origin = request.META.get("HTTP_ORIGIN", "")
        if not is_trusted_dev_origin(origin, settings.TRUSTED_DEV_ORIGIN_REGEXES):
            return super().enforce_csrf(request)

        def dummy_get_response(request):  # pragma: no cover
            return None

        check = CSRFCheck(dummy_get_response)
        check.process_request(request)
        # This check instance is request-local, so the added origin cannot affect other requests.
        check.allowed_origins_exact.add(origin)
        reason = check.process_view(request, None, (), {})
        if reason:
            raise exceptions.PermissionDenied(f"CSRF Failed: {reason}")
