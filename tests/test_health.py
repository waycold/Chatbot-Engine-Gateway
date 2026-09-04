"""Unit and Integration tests for Health & Root metadata endpoints."""
import pytest
from fastapi import status
from fastapi.testclient import TestClient
import httpx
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

    @pytest.mark.asyncio
    async def test_health_check_async(self, async_client: httpx.AsyncClient) -> None:
        """Verifies that asynchronous GET /health via ASGITransport returns 200 OK."""
        response = await async_client.get("/health")
        assert response.status_code == status.HTTP_200_OK
        data = response.json()
        assert data["status"] == "ok"

    def test_health_check_is_lightweight(self, sync_client: TestClient) -> None:
        """Verifies that /health is ultralightweight and does not require third-party dependencies."""
        # /health should respond immediately with JSON content type
        response = sync_client.get("/health")
        assert response.status_code == status.HTTP_200_OK
        assert "application/json" in response.headers.get("content-type", "")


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

    def test_all_dependencies_healthy_is_ok(self, sync_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
        """Redis + Django + a configured Gemini key together yield overall status 'ok'."""
        self._wire(monkeypatch, redis_ok=True, django_ok=True)
        monkeypatch.setattr(settings, "GEMINI_API_KEY", "real-configured-key")

        response = sync_client.get("/health/details")

        assert response.status_code == status.HTTP_200_OK
        data = response.json()
        assert data["status"] == "ok"
        assert data["redis_healthy"] is True
        assert data["django_healthy"] is True
        assert data["gemini_configured"] is True
        HealthResponse.model_validate(data)

    def test_redis_down_django_up_is_degraded_not_ok(
        self, sync_client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Regression guard: this is exactly the case the old `or` logic reported as 'ok'."""
        self._wire(monkeypatch, redis_ok=False, django_ok=True)
        monkeypatch.setattr(settings, "GEMINI_API_KEY", "real-configured-key")

        response = sync_client.get("/health/details")

        assert response.status_code == status.HTTP_200_OK
        data = response.json()
        assert data["status"] == "degraded"
        assert data["redis_healthy"] is False
        assert data["django_healthy"] is True

    def test_django_down_redis_up_is_degraded_not_ok(
        self, sync_client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Symmetric regression guard for the other half of the old `or` logic."""
        self._wire(monkeypatch, redis_ok=True, django_ok=False)
        monkeypatch.setattr(settings, "GEMINI_API_KEY", "real-configured-key")

        response = sync_client.get("/health/details")

        assert response.status_code == status.HTTP_200_OK
        data = response.json()
        assert data["status"] == "degraded"
        assert data["redis_healthy"] is True
        assert data["django_healthy"] is False

    def test_missing_gemini_key_is_degraded_even_with_dependencies_up(
        self, sync_client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Gemini was never checked before this fix; an empty key must now degrade status."""
        self._wire(monkeypatch, redis_ok=True, django_ok=True)
        monkeypatch.setattr(settings, "GEMINI_API_KEY", "")

        response = sync_client.get("/health/details")

        assert response.status_code == status.HTTP_200_OK
        data = response.json()
        assert data["status"] == "degraded"
        assert data["redis_healthy"] is True
        assert data["django_healthy"] is True
        assert data["gemini_configured"] is False

    def test_all_dependencies_down_is_degraded(
        self, sync_client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Full outage still reports 'degraded' (never crashes, never reports 'ok')."""
        self._wire(monkeypatch, redis_ok=False, django_ok=False)
        monkeypatch.setattr(settings, "GEMINI_API_KEY", "")

        response = sync_client.get("/health/details")

        assert response.status_code == status.HTTP_200_OK
        data = response.json()
        assert data["status"] == "degraded"
        assert data["redis_healthy"] is False
        assert data["django_healthy"] is False
        assert data["gemini_configured"] is False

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

    @pytest.mark.asyncio
    async def test_root_endpoint_async(self, async_client: httpx.AsyncClient) -> None:
        """Verifies asynchronous GET / response."""
        response = await async_client.get("/")
        assert response.status_code == status.HTTP_200_OK
        data = response.json()
        assert data.get("docs_url") == "/docs"


class TestDocsAndOpenAPI:
    """Test suite for Swagger documentation and OpenAPI specification generation."""

    def test_docs_swagger_ui_available(self, sync_client: TestClient) -> None:
        """Verifies that Swagger UI HTML is served at /docs."""
        response = sync_client.get("/docs")
        assert response.status_code == status.HTTP_200_OK
        assert "swagger-ui" in response.text.lower() or "html" in response.headers.get("content-type", "")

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
