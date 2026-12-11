from rest_framework.authentication import (
    SessionAuthentication as DRFSessionAuthentication,
)


class SessionAuthentication(DRFSessionAuthentication):
    def enforce_csrf(self, request):
        """Preserve DRF behavior for safe or exempt requests handled without middleware."""
        if not hasattr(request, "session") and (
            request.method in ("GET", "HEAD", "OPTIONS", "TRACE")
            or getattr(request, "_dont_enforce_csrf_checks", False)
        ):
            return
        super().enforce_csrf(request)
