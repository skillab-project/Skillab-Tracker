from django.conf import settings
from django.db import DatabaseError, connection
from django.http import JsonResponse


class HeavyEndpointProtectionMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response
        self.protected_paths = tuple(
            path.rstrip("/")
            for path in getattr(settings, "TRACKER_HEAVY_ENDPOINT_PATHS", ())
            if path
        )
        self.statement_timeout_ms = int(
            getattr(settings, "TRACKER_HEAVY_ENDPOINT_STATEMENT_TIMEOUT_MS", 0)
        )

    def __call__(self, request):
        protected = self._is_protected_path(request.path)
        timeout_enabled = protected and self.statement_timeout_ms > 0

        if timeout_enabled:
            self._set_statement_timeout(self.statement_timeout_ms)

        try:
            return self.get_response(request)
        except DatabaseError as exc:
            if timeout_enabled and self._is_statement_timeout(exc):
                return JsonResponse(
                    {
                        "detail": (
                            "Request timed out. Narrow the filters or try again later."
                        )
                    },
                    status=504,
                )
            raise
        finally:
            if timeout_enabled:
                try:
                    self._reset_statement_timeout()
                except DatabaseError:
                    connection.close()

    def _is_protected_path(self, path):
        normalized_path = path.rstrip("/")
        return any(
            normalized_path == protected_path
            or normalized_path.startswith(f"{protected_path}/")
            for protected_path in self.protected_paths
        )

    @staticmethod
    def _is_statement_timeout(exc):
        return "statement timeout" in str(exc).lower()

    @staticmethod
    def _set_statement_timeout(timeout_ms):
        with connection.cursor() as cursor:
            cursor.execute("SET statement_timeout = %s", [timeout_ms])

    @staticmethod
    def _reset_statement_timeout():
        with connection.cursor() as cursor:
            cursor.execute("SET statement_timeout = 0")
