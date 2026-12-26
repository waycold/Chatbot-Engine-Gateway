"""Unit and Integration tests for Health & Root metadata endpoints."""
import pytest
from fastapi import status
from fastapi.testclient import TestClient
from app import main as main_module
from app.core.config import settings
from app.schemas.payload import HealthResponse


class TestHealthEndpoint:
    """Test suite for the service healthcheck endpoint (/health)."""

    def test_health_check_sync(self, sync_client: TestClient) -> None:
        """Verifies that synchronous GET /health returns 200 OK and valid HealthResponse schema."""
        response = sync_client.get("/health")
        assert response.status_code == status.HTTP_200_OK

        data = response.json()
        assert data["status"] == "ok"
        assert "app_name" in data
        assert "environment" in data
        assert "version" in data

        # Validate strictly against Pydantic schema
        health_obj = HealthResponse.model_validate(data)
        assert health_obj.status == "ok"
        assert health_obj.version is not None

    def test_health_check_is_lightweight(
        self, sync_client: TestClient, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Verifies that /health is ultralightweight and never touches Redis or Django."""
        def _fail_if_called() -> None:
            raise AssertionError("/health must not touch external dependencies")

        monkeypatch.setattr(main_module, "get_memory_service", _fail_if_called)
        monkeypatch.setattr(main_module, "get_django_api_service", _fail_if_called)

        response = sync_client.get("/health")
        assert response.status_code == status.HTTP_200_OK
        assert "application/json" in response.headers.get("content-type", "")

    def test_ping_endpoint(self, sync_client: TestClient) -> None:
        """Verifies GET /ping returns minimal pong JSON."""
        response = sync_client.get("/ping")
        assert response.status_code == status.HTTP_200_OK
        assert response.json() == {"ping": "pong"}

    def test_cors_rejects_untrusted_origin(self, sync_client: TestClient) -> None:
        """Untrusted Origin headers must not receive access-control-allow-origin."""
        response = sync_client.get("/health", headers={"Origin": "https://evil.example.com"})
        assert response.status_code == status.HTTP_200_OK
        assert "access-control-allow-origin" not in response.headers


class _StubDependencyService:
    """Minimal async health-check double for Redis/Django stand-ins."""

    def __init__(self, healthy: bool) -> None:
        self._healthy = healthy

    async def health_check(self) -> bool:
        return self._healthy


class TestHealthDetailsEndpoint:
    """Test suite for the deep dependency healthcheck endpoint (/health/details).

    These pin down the AND-logic fix: overall status must be "ok" only when Redis,
    Django, AND a configured Gemini API key are ALL true -- not when any single one of
    them happens to be healthy (the previous, buggy `redis_ok or django_ok`).
    """

    def _wire(
        self,
        monkeypatch: pytest.MonkeyPatch,
        *,
        redis_ok: bool,
        django_ok: bool,
    ) -> None:
        """Patches the two singleton getters app.main.health_details() actually calls."""
        monkeypatch.setattr(main_module, "get_memory_service", lambda: _StubDependencyService(redis_ok))
        monkeypatch.setattr(main_module, "get_django_api_service", lambda: _StubDependencyService(django_ok))

    @pytest.mark.parametrize(
        "redis_ok,django_ok,gemini_key,expected_status",
        [
            (True, True, "real-configured-key", "ok"),
            (False, True, "real-configured-key", "degraded"),
            (True, False, "real-configured-key", "degraded"),
            (True, True, "", "degraded"),
            (False, False, "", "degraded"),
        ],
        ids=["all-healthy", "redis-down", "django-down", "missing-gemini-key", "all-down"],
    )
    def test_health_details_dependency_matrix(
        self,
        sync_client: TestClient,
        monkeypatch: pytest.MonkeyPatch,
        redis_ok: bool,
        django_ok: bool,
        gemini_key: str,
        expected_status: str,
    ) -> None:
        """Overall status is 'ok' iff Redis, Django, AND a Gemini API key are all healthy."""
        self._wire(monkeypatch, redis_ok=redis_ok, django_ok=django_ok)
        monkeypatch.setattr(settings, "GEMINI_API_KEY", gemini_key)

        response = sync_client.get("/health/details")

        assert response.status_code == status.HTTP_200_OK
        data = response.json()
        assert data["status"] == expected_status
        assert data["redis_healthy"] is redis_ok
        assert data["django_healthy"] is django_ok
        assert data["gemini_configured"] is bool(gemini_key)
        HealthResponse.model_validate(data)

    def test_gemini_configured_field_present_in_openapi_schema(self, sync_client: TestClient) -> None:
        """The new field is part of the public HealthResponse contract, not an ad hoc key."""
        response = sync_client.get("/openapi.json")
        assert response.status_code == status.HTTP_200_OK
        schema = response.json()
        health_schema = schema["components"]["schemas"]["HealthResponse"]["properties"]
        assert "gemini_configured" in health_schema


class TestRootEndpoint:
    """Test suite for Gateway Root metadata endpoint (/)."""

    def test_root_endpoint_metadata(self, sync_client: TestClient) -> None:
        """Verifies that GET / returns gateway metadata, documentation link, and version."""
        response = sync_client.get("/")
        assert response.status_code == status.HTTP_200_OK

        data = response.json()
        assert "name" in data
        assert "version" in data
        assert data.get("docs_url") == "/docs"
        assert data.get("health_url") == "/health"


class TestDocsAndOpenAPI:
    """Test suite for Swagger documentation and OpenAPI specification generation."""

    def test_docs_swagger_ui_available(self, sync_client: TestClient) -> None:
        """Verifies that Swagger UI HTML is served at /docs."""
        response = sync_client.get("/docs")
        assert response.status_code == status.HTTP_200_OK
        assert "swagger-ui" in response.text.lower()
        assert "html" in response.headers.get("content-type", "")

    def test_openapi_json_schema(self, sync_client: TestClient) -> None:
        """Verifies that the OpenAPI JSON schema is generated correctly."""
        response = sync_client.get("/openapi.json")
        assert response.status_code == status.HTTP_200_OK
        schema = response.json()
        assert "openapi" in schema
        assert "paths" in schema
        assert "/health" in schema["paths"]
        assert "/" in schema["paths"]


class TestCORSAndNotFound:
    """Test suite for CORS headers and error handling on undefined routes."""

    def test_cors_headers_on_allowed_origin(self, sync_client: TestClient) -> None:
        """Verifies that configured CORS origins receive Access-Control-Allow-Origin header."""
        allowed_origin = "http://localhost:3000"
        response = sync_client.get("/health", headers={"Origin": allowed_origin})
        assert response.status_code == status.HTTP_200_OK
        assert response.headers.get("access-control-allow-origin") == allowed_origin

    def test_cors_preflight_options(self, sync_client: TestClient) -> None:
        """Verifies that CORS preflight OPTIONS requests are handled with 200 OK."""
        response = sync_client.options(
            "/health",
            headers={
                "Origin": "http://localhost:3000",
                "Access-Control-Request-Method": "GET",
                "Access-Control-Request-Headers": "Content-Type",
            },
        )
        assert response.status_code == status.HTTP_200_OK
        assert response.headers.get("access-control-allow-origin") == "http://localhost:3000"

    def test_not_found_endpoint(self, sync_client: TestClient) -> None:
        """Verifies that non-existent routes return HTTP 404 Not Found."""
        response = sync_client.get("/non-existent-path")
        assert response.status_code == status.HTTP_404_NOT_FOUND
