"""Unit and Integration tests for Gateway Services (Django API, LLM Client, Redis Memory, Knowledge Base, Tools and Security)."""
import asyncio
import json
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Any, Optional
from unittest.mock import AsyncMock, MagicMock, patch
import pytest
from fastapi import HTTPException, status
import httpx
from app.agents.tools import (
    ALL_TOOL_DECLARATIONS,
    ANALYTICS_TOOL_DECLARATIONS,
    CATALOG_RAG_TOOL_DECLARATIONS,
    execute_tool,
)
from app.core.config import settings
from app.core.security import verify_internal_api_secret
from app.services.django_api import DjangoAPIService
from app.services.knowledge_base import KnowledgeBaseService
from app.services.llm_client import LLMClientService
from app.services.memory import RedisMemoryService
from tests.conftest import MockGenAIChunk, MockGenAIResponse, MockRedisBackend


# ==============================================================================
# Security & Internal API Secret Tests
# ==============================================================================

class TestSecurityService:
    """Test suite for internal authentication and secret verification."""

    @pytest.mark.asyncio
    async def test_verify_internal_api_secret_success(self) -> None:
        """Verifies that matching internal secret passes validation."""
        result = await verify_internal_api_secret(x_internal_secret="test-internal-secret-67890")
        assert result is True

    @pytest.mark.asyncio
    async def test_verify_internal_api_secret_missing(self) -> None:
        """Verifies that missing secret raises HTTP 401 Unauthorized."""
        with pytest.raises(HTTPException) as exc_info:
            await verify_internal_api_secret(x_internal_secret=None)
        assert exc_info.value.status_code == status.HTTP_401_UNAUTHORIZED
        assert "Invalid or missing" in exc_info.value.detail
        assert exc_info.value.headers.get("WWW-Authenticate") == "X-Internal-Secret"

    @pytest.mark.asyncio
    async def test_verify_internal_api_secret_invalid(self) -> None:
        """Verifies that invalid secret raises HTTP 401 Unauthorized."""
        with pytest.raises(HTTPException) as exc_info:
            await verify_internal_api_secret(x_internal_secret="wrong-secret-token")
        assert exc_info.value.status_code == status.HTTP_401_UNAUTHORIZED
        assert "Invalid or missing" in exc_info.value.detail


# ==============================================================================
# Django Monolith API Service Tests
# ==============================================================================

class TestDjangoAPIService:
    """Test suite for Django Monolith HTTP client communication service."""

    def test_django_api_service_default_init(self) -> None:
        """Verifies initialization with default configuration."""
        service = DjangoAPIService()
        assert service.base_url == "http://test-django:8000"
        assert service.internal_secret == "test-internal-secret-67890"
        assert service._headers["X-Internal-Secret"] == "test-internal-secret-67890"
        assert service._headers["Content-Type"] == "application/json"

    def test_django_api_service_custom_init(self) -> None:
        """Verifies custom base URL and secret overrides."""
        service = DjangoAPIService(
            base_url="https://api.monolith.company.com/v2/",
            internal_secret="custom-secret-key",
        )
        assert service.base_url == "https://api.monolith.company.com/v2"
        assert service.internal_secret == "custom-secret-key"
        assert service._headers["X-Internal-Secret"] == "custom-secret-key"

    @pytest.mark.asyncio
    async def test_django_api_service_get_client(self) -> None:
        """Verifies that get_client returns configured httpx.AsyncClient."""
        service = DjangoAPIService()
        client = await service.get_client()
        assert isinstance(client, httpx.AsyncClient)
        assert str(client.base_url).rstrip("/") == "http://test-django:8000"
        assert client.headers.get("x-internal-secret") == "test-internal-secret-67890"
        await client.aclose()

    @pytest.mark.asyncio
    async def test_django_api_service_mock_call(self) -> None:
        """Verifies DjangoAPIService.search_catalog sends internal headers and shapes items."""
        captured_requests: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            captured_requests.append(request)
            return httpx.Response(
                status_code=200,
                json={
                    "items": [
                        {
                            "id": 1,
                            "title": "Sony WH-1000XM5 Wireless Noise-Canceling Headphones",
                            "slug": "sony-wh-1000xm5-wireless-noise-canceling-headphones",
                            "price": 348.0,
                            "stock": 24,
                            "brand": "Sony",
                            "category": "Audio",
                        }
                    ]
                },
            )

        service = DjangoAPIService()
        service._client = httpx.AsyncClient(
            base_url=service.base_url,
            headers=service._headers,
            transport=httpx.MockTransport(handler),
        )
        try:
            results = await service.search_catalog(query="Sony", limit=5)
        finally:
            await service.close()

        assert len(captured_requests) == 1
        assert captured_requests[0].url.path == "/api/v1/internal/catalog/search/"
        assert captured_requests[0].headers.get("x-internal-secret") == "test-internal-secret-67890"
        assert len(results) == 1
        assert results[0]["title"] == "Sony WH-1000XM5 Wireless Noise-Canceling Headphones"
        assert results[0]["name"] == "Sony WH-1000XM5 Wireless Noise-Canceling Headphones"

    @pytest.mark.asyncio
    async def test_django_api_service_search_catalog_scoring(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Verifies local fallback search_catalog token scoring and match prioritization."""
        monkeypatch.setattr(settings, "ENABLE_MOCK_FALLBACK", True)
        service = DjangoAPIService()
        results = await service.search_catalog(query="Headphones", limit=3)
        assert len(results) > 0
        assert "Headphones" in results[0]["title"] or "headphones" in results[0]["description"].lower()

    @pytest.mark.asyncio
    async def test_django_api_service_timeout_handling(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Verifies search_catalog raises DjangoCatalogError and other methods return error on timeout."""
        from app.services.django_api import DjangoCatalogError

        monkeypatch.setattr(settings, "ENABLE_MOCK_FALLBACK", False)

        def timeout_handler(request: httpx.Request) -> httpx.Response:
            raise httpx.TimeoutException("Connection timed out to Django", request=request)

        service = DjangoAPIService()
        service._client = httpx.AsyncClient(
            base_url=service.base_url,
            headers=service._headers,
            transport=httpx.MockTransport(timeout_handler),
        )
        try:
            with pytest.raises(DjangoCatalogError):
                await service.search_catalog(query="Headphones", limit=3)
            health = await service.get_inventory_health()
        finally:
            await service.close()

        assert health["status"] == "error"

    @pytest.mark.asyncio
    async def test_django_api_service_reuses_single_http_client_across_calls(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Proves exactly ONE httpx.AsyncClient is constructed across several calls to
        different DjangoAPIService methods, and that no call leaves the shared client
        closed -- the only real way to catch the closed-client regression this
        refactor guards against.

        If any call site still wrapped `get_client()`'s return value in
        `async with client:`, that method -- IF it is the first one to ever touch a
        fresh (`UNOPENED`) client -- would invoke `AsyncClient.__aexit__` and CLOSE the
        shared client right after its own request, silently breaking every subsequent
        Django call for the rest of the process's life (a failure this service's own
        try/except-and-fall-back-to-mock pattern would happily mask as "still
        working"). `_ensure_client()` recreates a fresh client whenever `self._client`
        is closed, so a construction-count check alone is only conclusive when the
        method under test is the FIRST client-touching call on that instance -- hence
        each method below gets its own brand-new service first, before the combined
        multi-method reuse check at the end.
        """
        def ok_handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/api/v1/internal/catalog/search/":
                return httpx.Response(200, json={"items": []})
            return httpx.Response(200, json={"status": "success", "items": [], "ranking": []})

        ok_transport = httpx.MockTransport(ok_handler)

        def _ok_ensure_client(self_svc: DjangoAPIService) -> httpx.AsyncClient:
            if self_svc._client is None or self_svc._client.is_closed:
                self_svc._client = httpx.AsyncClient(
                    base_url=self_svc.base_url,
                    headers=self_svc._headers,
                    timeout=self_svc.timeout,
                    transport=ok_transport,
                )
            return self_svc._client

        monkeypatch.setattr(DjangoAPIService, "_ensure_client", _ok_ensure_client)

        async def call_first_and_inspect(method_name: str, kwargs: dict[str, Any]) -> tuple[int, bool]:
            """Calls `method_name` as the FIRST client-touching op on a fresh service.

            Returns (construction_count, client_is_closed_afterwards).
            """
            construction_count = 0
            real_init = httpx.AsyncClient.__init__

            def counting_init(self: httpx.AsyncClient, *args: Any, **kwargs2: Any) -> None:
                nonlocal construction_count
                construction_count += 1
                real_init(self, *args, **kwargs2)

            service = DjangoAPIService()
            with patch.object(httpx.AsyncClient, "__init__", counting_init):
                await getattr(service, method_name)(**kwargs)
            closed = service._client is None or service._client.is_closed
            await service.close()
            return construction_count, closed

        for method_name, kwargs in [
            ("search_catalog", {"query": "cloud", "limit": 1}),
            ("get_inventory_health", {"status_filter": "all", "limit": 1}),
            ("get_product_profitability", {"limit": 1}),
        ]:
            count, closed = await call_first_and_inspect(method_name, kwargs)
            assert count == 1, (
                f"{method_name} constructed {count} httpx.AsyncClient instances on a "
                f"single call (expected 1)."
            )
            assert closed is False, (
                f"{method_name} left the shared httpx.AsyncClient CLOSED after a single "
                f"call -- it is very likely still wrapping `get_client()`'s result in "
                f"`async with client:`, which would silently break every later Django call."
            )

        # And prove genuine reuse: several calls to different methods on ONE instance
        # must only ever construct the underlying client once, in whatever order.
        construction_count = 0
        real_init = httpx.AsyncClient.__init__

        def counting_init(self: httpx.AsyncClient, *args: Any, **kwargs: Any) -> None:
            nonlocal construction_count
            construction_count += 1
            real_init(self, *args, **kwargs)

        service = DjangoAPIService()
        with patch.object(httpx.AsyncClient, "__init__", counting_init):
            await service.search_catalog(query="cloud", limit=1)
            await service.get_inventory_health(status_filter="all", limit=1)
            await service.get_product_profitability(limit=1)

        assert construction_count == 1, (
            f"Expected exactly 1 httpx.AsyncClient construction across 3 sequential "
            f"method calls on one service instance, got {construction_count} -- the "
            f"shared client is being closed and recreated somewhere."
        )
        await service.close()


# ==============================================================================
# Ticket BE-05: 8 Specialized Endpoints and Tool Execution Tests
# ==============================================================================

class TestDjangoAPIExtendedEndpointsAndTools:
    """Test suite for Ticket BE-05: internal endpoints and LLM tools under ENABLE_MOCK_FALLBACK=False."""

    @staticmethod
    def _build_service(handler: Any) -> DjangoAPIService:
        service = DjangoAPIService()
        service._client = httpx.AsyncClient(
            base_url=service.base_url,
            headers=service._headers,
            transport=httpx.MockTransport(handler),
        )
        return service

    @pytest.mark.asyncio
    async def test_query_sales_analytics(self) -> None:
        """Verifies dynamic sales query endpoint wire request and response without mock fallback."""
        seen: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            return httpx.Response(
                200,
                json={
                    "status": "success",
                    "date_from": "2026-07-01",
                    "date_to": "2026-08-23",
                    "dimension": "category",
                    "aggregates": {"total_revenue_usd": 148500.0},
                    "breakdown": [{"dimension_value": "Audio", "revenue_usd": 85000.0}],
                },
            )

        service = self._build_service(handler)
        try:
            res = await service.query_sales_analytics(
                date_from="2026-07-01",
                date_to="2026-08-23",
                dimension="category",
                user_token="staff-jwt",
            )
        finally:
            await service.close()

        assert len(seen) == 1
        assert seen[0].url.path == "/api/v1/internal/analytics/query/"
        assert dict(seen[0].url.params) == {
            "dimension": "category",
            "date_from": "2026-07-01",
            "date_to": "2026-08-23",
        }
        assert seen[0].headers.get("authorization") == "Bearer staff-jwt"
        assert res.get("status") == "success"
        assert res["aggregates"]["total_revenue_usd"] == 148500.0
        assert len(res["breakdown"]) == 1

    @pytest.mark.asyncio
    async def test_get_inventory_health(self) -> None:
        """Verifies inventory health endpoint wire request and response without mock fallback."""
        seen: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            return httpx.Response(
                200,
                json={
                    "status": "success",
                    "total_products_tracked": 18,
                    "items": [{"id": 9, "title": "Out of stock item", "stock": 0, "status": "out_of_stock"}],
                },
            )

        service = self._build_service(handler)
        try:
            res = await service.get_inventory_health(status_filter="all", limit=5, user_token="staff-jwt")
        finally:
            await service.close()

        assert len(seen) == 1
        assert seen[0].url.path == "/api/v1/internal/inventory/health/"
        assert dict(seen[0].url.params) == {"status_filter": "all", "limit": "5"}
        assert seen[0].headers.get("authorization") == "Bearer staff-jwt"
        assert res.get("status") == "success"
        assert res["total_products_tracked"] == 18
        assert len(res["items"]) == 1

    @pytest.mark.asyncio
    async def test_get_inventory_health_stock_matches_fixture_for_every_product(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Cross-consistency regression: `get_inventory_health`'s fallback must report
        the SAME stock as `tests/fixtures/catalog_fixture.json` for every single product id, and
        must agree with the independent `verify_items` (live stock re-check) path too.

        A previous hardcoded mock fallback silently contradicted the fixture for
        products 2 and 4 (wrong stock, and a fabricated product name/id-4 that did not
        exist in the fixture at all). This test covers EVERY fixture id, not just the
        two that happened to be caught before, so any future re-introduction of a
        hand-invented inventory number fails here immediately.
        """
        monkeypatch.setattr(settings, "ENABLE_MOCK_FALLBACK", True)
        fixture = json.loads(Path("tests/fixtures/catalog_fixture.json").read_text(encoding="utf-8"))
        fixture_items = fixture["items"]
        assert len(fixture_items) > 0

        service = DjangoAPIService()

        inv_res = await service.get_inventory_health(status_filter="all", limit=len(fixture_items))
        assert inv_res.get("status") == "success"
        inv_stock_by_id = {item["id"]: item["stock"] for item in inv_res["items"]}
        assert len(inv_stock_by_id) == len(fixture_items), (
            "get_inventory_health did not list every fixture product even though "
            "limit covered them all."
        )

        # Independent path: verify_items is the live stock/price re-check used by the
        # RAG/catalog flows, so agreement here proves get_inventory_health did not
        # quietly fork its own copy of the catalog.
        verify_res = await service.verify_items(item_ids=[item["id"] for item in fixture_items])
        assert verify_res.get("status") == "success"
        verify_stock_by_id = {item["id"]: item["stock"] for item in verify_res["items"]}

        for item in fixture_items:
            product_id = item["id"]
            expected_stock = item["stock"]
            assert inv_stock_by_id[product_id] == expected_stock, (
                f"get_inventory_health reported stock={inv_stock_by_id[product_id]} for "
                f"product {product_id}, but the fixture says {expected_stock}."
            )
            assert verify_stock_by_id[product_id] == expected_stock, (
                f"verify_items reported stock={verify_stock_by_id[product_id]} for "
                f"product {product_id}, but the fixture says {expected_stock}."
            )

    @pytest.mark.asyncio
    async def test_get_product_profitability(self) -> None:
        """Verifies product profitability & gross margin endpoint wire request without mock fallback."""
        seen: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            return httpx.Response(
                200,
                json={
                    "status": "success",
                    "group_by": "category",
                    "overall_gross_margin_pct": 41.2,
                    "ranking": [{"name": "Gaming", "margin_pct": 28.5, "revenue_usd": 24300.0}],
                },
            )

        service = self._build_service(handler)
        try:
            res = await service.get_product_profitability(
                group_by="category",
                limit=5,
                date_from="2026-11-01",
                date_to="2026-11-30",
                user_token="staff-jwt",
            )
        finally:
            await service.close()

        assert len(seen) == 1
        assert seen[0].url.path == "/api/v1/internal/analytics/margins/"
        assert dict(seen[0].url.params) == {
            "group_by": "category",
            "limit": "5",
            "date_from": "2026-11-01",
            "date_to": "2026-11-30",
        }
        assert seen[0].headers.get("authorization") == "Bearer staff-jwt"
        assert res.get("status") == "success"
        assert res["overall_gross_margin_pct"] == 41.2
        assert len(res["ranking"]) == 1

    @pytest.mark.asyncio
    async def test_get_funnel_and_cart_metrics(self) -> None:
        """Verifies conversion funnel and cart abandonment endpoint wire request without mock fallback."""
        seen: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            return httpx.Response(
                200,
                json={
                    "status": "success",
                    "timeframe": "30d",
                    "funnel_stages": {"product_views": 1000, "completed_orders": 48},
                    "cart_abandonment_rate_pct": 64.5,
                },
            )

        service = self._build_service(handler)
        try:
            res = await service.get_funnel_and_cart_metrics(timeframe="30d", user_token="staff-jwt")
        finally:
            await service.close()

        assert len(seen) == 1
        assert seen[0].url.path == "/api/v1/internal/analytics/funnel/"
        assert dict(seen[0].url.params) == {"timeframe": "30d"}
        assert res.get("status") == "success"
        assert "funnel_stages" in res
        assert res["cart_abandonment_rate_pct"] == 64.5

    @pytest.mark.asyncio
    async def test_get_customer_reviews_summary(self) -> None:
        """Verifies reviews sentiment and star rating summary endpoint without mock fallback."""
        seen: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            return httpx.Response(
                200,
                json={"status": "success", "average_rating": 4.6, "total_reviews": 128},
            )

        service = self._build_service(handler)
        try:
            res = await service.get_customer_reviews_summary(sentiment="all", user_token="staff-jwt")
        finally:
            await service.close()

        assert len(seen) == 1
        assert seen[0].url.path == "/api/v1/internal/catalog/reviews-summary/"
        assert dict(seen[0].url.params) == {"sentiment": "all"}
        assert res.get("status") == "success"
        assert res["average_rating"] == 4.6

    @pytest.mark.asyncio
    async def test_get_customer_segmentation(self) -> None:
        """Verifies customer RFM insights endpoint wire request without mock fallback."""
        seen: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            return httpx.Response(
                200,
                json={"status": "success", "segments": {"vip": 48, "at_risk": 62}},
            )

        service = self._build_service(handler)
        try:
            res = await service.get_customer_segmentation(segment="all", user_token="staff-jwt")
        finally:
            await service.close()

        assert len(seen) == 1
        assert seen[0].url.path == "/api/v1/internal/customers/insights/"
        assert dict(seen[0].url.params) == {"segment": "all"}
        assert res.get("status") == "success"
        assert res["segments"]["vip"] == 48

    @pytest.mark.asyncio
    async def test_semantic_catalog_search(self) -> None:
        """Verifies conceptual semantic search endpoint wire request without mock fallback."""
        seen: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            return httpx.Response(
                200,
                json={
                    "status": "success",
                    "items": [
                        {
                            "id": 1,
                            "title": "Sony WH-1000XM5 Wireless Noise-Canceling Headphones",
                            "slug": "sony-wh-1000xm5-wireless-noise-canceling-headphones",
                            "price": 348.0,
                            "stock": 24,
                            "brand": "Sony",
                            "category": "Audio",
                            "semantic_score": 0.91,
                        }
                    ],
                },
            )

        service = self._build_service(handler)
        try:
            res = await service.semantic_catalog_search(query="wireless headphones", top_k=3)
        finally:
            await service.close()

        assert len(seen) == 1
        assert seen[0].url.path == "/api/v1/internal/catalog/semantic-search/"
        assert res.get("status") == "success"
        assert len(res["items"]) == 1
        assert res["items"][0]["semantic_score"] == 0.91

    @pytest.mark.asyncio
    async def test_execute_raw_sql_sandbox_allowed_query(self) -> None:
        """Verifies safe SELECT execution sends exact `sql_query` wire payload without mock fallback."""
        seen_bodies: list[dict[str, Any]] = []
        seen_headers: list[dict[str, str]] = []

        def handler(request: httpx.Request) -> httpx.Response:
            assert request.url.path == "/api/v1/internal/query/raw-read/"
            seen_bodies.append(json.loads(request.content.decode("utf-8")))
            seen_headers.append(dict(request.headers))
            return httpx.Response(
                200,
                json={
                    "status": "success",
                    "columns": ["id", "title", "price"],
                    "data": [[1, "Sony WH-1000XM5", 348.0]],
                    "rows_returned": 1,
                },
            )

        service = self._build_service(handler)
        sql = "SELECT id, title, price FROM catalog_item LIMIT 5;"
        try:
            res = await service.execute_raw_sql_sandbox(sql_query=sql, max_rows=5, user_token="staff-jwt")
        finally:
            await service.close()

        assert seen_bodies == [{"sql_query": sql, "max_rows": 5}]
        assert seen_headers[0].get("authorization") == "Bearer staff-jwt"
        assert res.get("status") == "success"
        assert res["columns"] == ["id", "title", "price"]
        assert res["data"] == [[1, "Sony WH-1000XM5", 348.0]]

    @pytest.mark.asyncio
    async def test_execute_raw_sql_sandbox_rejects_dml_ddl(self) -> None:
        """Verifies defensive rejection of dangerous SQL keywords (DROP, DELETE, UPDATE)."""
        service = DjangoAPIService()
        res = await service.execute_raw_sql_sandbox(sql_query="DROP TABLE users;", max_rows=5)
        assert res.get("status") == "error"
        assert "Safety violation" in res.get("error", "")

    @pytest.mark.asyncio
    async def test_execute_tool_dispatcher(self) -> None:
        """Verifies the centralized execute_tool dispatcher and the tool-set inventory.

        The analytics set went from 8 declarations to 7: `semantic_catalog_search` was
        moved out into `CATALOG_RAG_TOOL_DECLARATIONS`, where it gained pgvector
        semantics and hard metadata filters. Catalog retrieval is an e-commerce concern,
        and keeping it in the analytics set would have exposed it alongside the
        privileged SQL console. The counts are asserted on all three sets so that a tool
        silently drifting between sets — especially INTO the analytics set — fails here.
        """
        from app.services.django_api import get_django_api_service

        assert len(ANALYTICS_TOOL_DECLARATIONS) == 8
        assert len(CATALOG_RAG_TOOL_DECLARATIONS) == 6
        assert len(ALL_TOOL_DECLARATIONS) == 14

        analytics_names = {declaration["name"] for declaration in ANALYTICS_TOOL_DECLARATIONS}
        catalog_names = {declaration["name"] for declaration in CATALOG_RAG_TOOL_DECLARATIONS}
        assert "semantic_catalog_search" not in analytics_names
        assert "semantic_catalog_search" in catalog_names
        assert "browse_catalog" in catalog_names
        assert "get_product_reviews" in catalog_names
        assert "get_customer_reviews_summary" in analytics_names
        assert "lookup_catalog_product" in analytics_names
        assert not analytics_names & catalog_names, "the two tool sets must not overlap"

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/api/v1/internal/inventory/health/":
                return httpx.Response(200, json={"status": "success", "items": []})
            if request.url.path == "/api/v1/internal/analytics/query/":
                return httpx.Response(200, json={"status": "success", "breakdown": []})
            return httpx.Response(404, json={"detail": "unexpected"})

        service = get_django_api_service()
        service._client = httpx.AsyncClient(
            base_url=service.base_url,
            headers=service._headers,
            transport=httpx.MockTransport(handler),
        )
        try:
            # Test tool dispatcher for inventory
            inv_res = await execute_tool("get_inventory_health", {"status_filter": "critical", "limit": 2})
            assert inv_res.get("status") == "success"

            # Test tool dispatcher for sales
            sales_res = await execute_tool("query_sales_analytics", {"dimension": "category"})
            assert sales_res.get("status") == "success"

            # Test tool dispatcher for unknown tool
            unknown_res = await execute_tool("non_existent_tool", {})
            assert unknown_res.get("status") == "error"
        finally:
            await service.close()


# ==============================================================================
# Google GenAI LLM Client Service Tests
# ==============================================================================

class TestLLMClientService:
    """Test suite for Google GenAI LLM Client Service."""

    def test_llm_client_default_init(self) -> None:
        """Verifies initialization with default Gemini API Key."""
        service = LLMClientService()
        assert service.api_key == "test-mock-gemini-key-12345"
        assert service._client is None

    def test_llm_client_custom_init(self) -> None:
        """Verifies initialization with explicit API Key."""
        service = LLMClientService(api_key="custom-gemini-key-999")
        assert service.api_key == "custom-gemini-key-999"

    def test_llm_client_candidate_models_fallback_order(self) -> None:
        """Verifies ordered list of candidate models for fallback."""
        service = LLMClientService()
        models = service._get_candidate_models("gemini-custom")
        assert models[0] == "gemini-custom"
        assert "gemini-3.7-flash" in models
        assert "gemini-3.5-flash-lite" in models
        assert "gemini-3.1-pro-preview" in models

    def test_llm_client_fallback_distinguishes_missing_key_vs_configured_key(self) -> None:
        """Verifies that fallback message does not falsely claim unconfigured key when key is set."""
        # Unconfigured key scenario
        unconfigured_service = LLMClientService(api_key="your-google-ai-studio-api-key-here")
        resp_unconf = unconfigured_service._generate_fallback_response("Hello")
        assert "Configure GEMINI_API_KEY" in resp_unconf

        # Configured key with error scenario
        configured_service = LLMClientService(api_key="AIzaSyA1234567890abcdefghijklmnopqrstuv")
        resp_conf = configured_service._generate_fallback_response("Hello", error_context=Exception("503 Overloaded"))
        assert "Configure GEMINI_API_KEY" not in resp_conf
        assert "temporary contingency mode" in resp_conf

    @pytest.mark.asyncio
    async def test_llm_client_mock_completion(self, mock_genai_client: MagicMock) -> None:
        """Verifies LLMClientService.generate_content invokes the async GenAI client."""
        service = LLMClientService()
        service._client = mock_genai_client

        result = await service.generate_content(contents="Hello Gemini")

        assert result == "Asynchronous AI Response"
        mock_genai_client.aio.models.generate_content.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_llm_client_mock_streaming(self, mock_genai_client: MagicMock) -> None:
        """Verifies LLMClientService.generate_content_stream yields streamed tokens."""
        service = LLMClientService()
        service._client = mock_genai_client

        tokens = [
            chunk async for chunk in service.generate_content_stream(contents="Give me an introduction")
        ]

        assert len(tokens) == 4
        assert tokens[0] == "Hello, "
        assert "".join(tokens) == "Hello, I am the specialized AI agent. How can I assist you today?"

    @pytest.mark.asyncio
    async def test_llm_client_rate_limit_error_handling(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Verifies LLMClientService retries HTTP 429 rate limits and degrades to contingency."""
        mock_client = MagicMock()
        mock_client.aio = MagicMock()
        mock_client.aio.models = MagicMock()
        mock_client.aio.models.generate_content = AsyncMock(
            side_effect=Exception("429 RESOURCE_EXHAUSTED: Quota exceeded"),
        )

        mock_sleep = AsyncMock()
        monkeypatch.setattr("app.services.llm_client.asyncio.sleep", mock_sleep)

        service = LLMClientService(api_key="AIzaSyA1234567890abcdefghijklmnopqrstuv")
        service._client = mock_client

        result = await service.generate_content(contents="Test")

        assert mock_client.aio.models.generate_content.call_count > len(service._get_candidate_models())
        assert mock_sleep.await_count >= 1
        assert "temporary contingency mode" in result

    # --------------------------------------------------------------------------
    # Real-method retry / fallback coverage (Fase 5).
    #
    # The three tests above only ever exercise the injected mock object directly
    # (`service._client.models.generate_content(...)`) -- they never call the real
    # public methods below, so the exponential-backoff-with-jitter retry, the
    # transient-vs-non-transient classification, and the model-fallback-between-
    # candidates logic inside `generate_content` / `generate_raw` had zero real
    # coverage: a regression there could not have been caught by the tests above.
    #
    # `google.genai.Client` exposes the async surface as `client.aio.models.*`, and
    # `generate_content`/`generate_raw` both prefer that surface when present
    # (`hasattr(client, "aio") and hasattr(client.aio, "models")`), so the mocks
    # below configure `mock_client.aio.models.generate_content` as an `AsyncMock`
    # -- a bare `MagicMock()` would auto-vivify a non-async `.aio.models` attribute
    # that silently bypasses whatever `side_effect` was set on `.models` instead.
    # --------------------------------------------------------------------------

    @pytest.mark.asyncio
    async def test_llm_client_generate_content_retries_transient_error_then_succeeds(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """REGRESSION: `generate_content` must retry a transient error with backoff and recover.

        Sensitive to two independent regressions:
          1. A broken/removed retry loop -- the client would be called only once and
             the transient exception would never be recovered from (asserted via
             `call_count == 2` together with the successful return value).
          2. A broken/removed backoff wait -- even if the retry loop itself still
             worked, deleting the `await asyncio.sleep(...)` call would mean the
             mocked `asyncio.sleep` is never awaited (asserted directly).
        """
        mock_client = MagicMock()
        mock_client.aio = MagicMock()
        mock_client.aio.models = MagicMock()
        mock_client.aio.models.generate_content = AsyncMock(
            side_effect=[
                Exception("503 Service Unavailable: The model is overloaded."),
                MockGenAIResponse(text="Recovered after transient retry."),
            ]
        )

        service = LLMClientService()
        service._client = mock_client

        mock_sleep = AsyncMock()
        monkeypatch.setattr("app.services.llm_client.asyncio.sleep", mock_sleep)

        result = await service.generate_content(contents="Hello Gemini")

        assert result == "Recovered after transient retry."
        assert mock_client.aio.models.generate_content.call_count == 2
        mock_sleep.assert_awaited_once()
        assert mock_sleep.await_args.args[0] > 0

    @pytest.mark.asyncio
    async def test_llm_client_generate_content_non_transient_error_fails_fast_no_retries(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """REGRESSION: a non-transient error must NOT be retried with backoff.

        Every candidate model raises the same non-transient error, so a correct
        implementation attempts each candidate exactly once (no intra-model retry)
        and never sleeps. Misclassifying this error as transient would both call
        the client many more times (up to `max_retries` per candidate) and invoke
        `asyncio.sleep`, so both assertions below are sensitive to that regression.
        """
        mock_client = MagicMock()
        mock_client.aio = MagicMock()
        mock_client.aio.models = MagicMock()
        mock_client.aio.models.generate_content = AsyncMock(
            side_effect=Exception("400 INVALID_ARGUMENT: malformed request body"),
        )

        service = LLMClientService(api_key="AIzaSyA1234567890abcdefghijklmnopqrstuv")
        service._client = mock_client
        candidate_count = len(service._get_candidate_models())

        mock_sleep = AsyncMock()
        monkeypatch.setattr("app.services.llm_client.asyncio.sleep", mock_sleep)

        result = await service.generate_content(contents="Hello Gemini")

        assert "temporary contingency mode" in result
        assert mock_client.aio.models.generate_content.call_count == candidate_count
        mock_sleep.assert_not_called()

    @pytest.mark.asyncio
    async def test_llm_client_generate_content_falls_through_on_model_unavailable(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """REGRESSION: an unavailable/unknown model must fall through to the next candidate.

        The first candidate model 404s; a correct implementation switches to the
        next candidate immediately (no backoff wait) rather than retrying the same
        dead model or giving up outright.

        The error message deliberately ALSO contains a transient indicator
        ("unavailable"). This matters: if `_is_model_unavailable_error` were broken
        (e.g. always returned False), the error would still not raise -- it would
        just be reclassified as a *transient* error on the SAME dead model and get
        retried there with a backoff sleep instead of moving to the next candidate.
        Both the total call count AND the final text would then coincidentally
        still match (the second scripted side effect would simply be consumed as a
        same-model retry instead of a next-candidate call), so `mock_sleep`
        actually firing is what exposes that regression -- a message that could
        only ever be read as "model unavailable" would not.
        """
        mock_client = MagicMock()
        mock_client.aio = MagicMock()
        mock_client.aio.models = MagicMock()
        mock_client.aio.models.generate_content = AsyncMock(
            side_effect=[
                Exception("404 NOT_FOUND: model 'my-custom-model' is unavailable / not found"),
                MockGenAIResponse(text="Served by fallback candidate model."),
            ]
        )

        service = LLMClientService()
        service._client = mock_client

        mock_sleep = AsyncMock()
        monkeypatch.setattr("app.services.llm_client.asyncio.sleep", mock_sleep)

        result = await service.generate_content(contents="Hello Gemini", model="my-custom-model")

        assert result == "Served by fallback candidate model."
        assert mock_client.aio.models.generate_content.call_count == 2
        mock_sleep.assert_not_called()

    @pytest.mark.asyncio
    async def test_llm_client_generate_raw_retries_transient_error_then_succeeds(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """REGRESSION: `generate_raw` (used by the tool-calling loop) must also retry+backoff.

        `generate_raw` duplicates the retry/backoff/fallback logic of `generate_content`
        but returns the raw SDK response instead of collapsing it to `.text`; it had
        the same zero real coverage and can regress independently.
        """
        mock_client = MagicMock()
        mock_client.aio = MagicMock()
        mock_client.aio.models = MagicMock()
        raw_response = MockGenAIResponse(text="Raw response after retry.")
        mock_client.aio.models.generate_content = AsyncMock(
            side_effect=[
                Exception("503 UNAVAILABLE: overloaded"),
                raw_response,
            ]
        )

        service = LLMClientService()
        service._client = mock_client

        mock_sleep = AsyncMock()
        monkeypatch.setattr("app.services.llm_client.asyncio.sleep", mock_sleep)

        result = await service.generate_raw(contents="Hello Gemini")

        assert result is raw_response
        assert mock_client.aio.models.generate_content.call_count == 2
        mock_sleep.assert_awaited_once()


# ==============================================================================
# Redis Memory Service Tests
# ==============================================================================

class TestRedisMemoryService:
    """Test suite for Redis Session & Context Memory Service."""

    def test_memory_service_default_init(self) -> None:
        """Verifies initialization with default Redis URL."""
        service = RedisMemoryService()
        assert service.redis_url == "redis://localhost:6379/15"
        assert service._redis_client is None

    def test_memory_service_custom_init(self) -> None:
        """Verifies initialization with custom Redis URL."""
        service = RedisMemoryService(redis_url="redis://custom-redis-host:6380/2")
        assert service.redis_url == "redis://custom-redis-host:6380/2"

    @pytest.mark.asyncio
    async def test_memory_service_session_cache_operations(self, mock_memory_service: RedisMemoryService) -> None:
        """Verifies add_message, get_history, and clear_history use the real Redis key schema."""
        client = mock_memory_service._redis_client
        assert client is not None

        await mock_memory_service.add_message(session_id="sess_100", role="user", content="Hola")

        assert "gateway:session:sess_100:messages" in client.store
        history = await mock_memory_service.get_history("sess_100")
        assert len(history) == 1
        assert history[0]["role"] == "user"
        assert history[0]["content"] == "Hola"

        await mock_memory_service.clear_history("sess_100")
        assert await mock_memory_service.get_history("sess_100") == []
        assert "gateway:session:sess_100:messages" not in client.store

    @pytest.mark.asyncio
    async def test_memory_service_conversation_history_list(self, mock_memory_service: RedisMemoryService) -> None:
        """Verifies ordered retrieval and limit slicing through RedisMemoryService."""
        await mock_memory_service.add_message(session_id="sess_200", role="user", content="Hola")
        await mock_memory_service.add_message(session_id="sess_200", role="model", content="Hola, ¿cómo estás?")
        await mock_memory_service.add_message(session_id="sess_200", role="user", content="Necesito soporte")

        full_history = await mock_memory_service.get_history("sess_200", limit=10)
        assert [m["content"] for m in full_history] == [
            "Hola",
            "Hola, ¿cómo estás?",
            "Necesito soporte",
        ]

        tail_history = await mock_memory_service.get_history("sess_200", limit=2)
        assert [m["content"] for m in tail_history] == [
            "Hola, ¿cómo estás?",
            "Necesito soporte",
        ]

    @pytest.mark.asyncio
    async def test_add_message_persists_agent_id(self, mock_memory_service: RedisMemoryService) -> None:
        """REGRESSION (session isolation): `agent_id` must round-trip through storage.

        `build_conversation_contents` (app/agents/base.py) relies on this tag being
        present on read to filter out another agent's turns from a shared session_id.
        """
        await mock_memory_service.add_message(
            session_id="sess_iso_1", role="model", content="ecommerce response", agent_id="ecommerce",
        )
        await mock_memory_service.add_message(
            session_id="sess_iso_1", role="model", content="analytics response", agent_id="analytics",
        )
        await mock_memory_service.add_message(
            session_id="sess_iso_1", role="model", content="legacy untagged response",
        )

        history = await mock_memory_service.get_history("sess_iso_1", limit=10)

        assert [item["agent_id"] for item in history] == ["ecommerce", "analytics", None]

    @pytest.mark.asyncio
    async def test_memory_service_redis_failure_resilience(self) -> None:
        """Verifies RedisMemoryService falls back to in-memory store when Redis raises."""
        failing_client = MagicMock()
        failing_client.rpush = AsyncMock(side_effect=ConnectionError("Redis connection refused"))
        failing_client.lrange = AsyncMock(side_effect=ConnectionError("Redis connection refused"))
        failing_client.pipeline.side_effect = ConnectionError("Redis connection refused")

        service = RedisMemoryService()
        service._redis_client = failing_client

        await service.add_message(session_id="sess_fail", role="user", content="Hola")
        history = await service.get_history("sess_fail")

        assert len(history) == 1
        assert history[0]["content"] == "Hola"

    @pytest.mark.asyncio
    async def test_add_message_with_healthy_redis_does_not_write_fallback_store(
        self, mock_memory_service: RedisMemoryService,
    ) -> None:
        """REGRESSION: `add_message` must NOT mirror into the in-memory fallback store
        while Redis writes are actually succeeding -- only a missing Redis client, or a
        genuinely failed write, may still land there (see `test_add_message_falls_back_
        to_in_memory_store_when_redis_write_fails` below for that path).

        Before this fix, `add_message` wrote into the fallback store "always, for
        consistency", so this store grew by one entry per message forever even with
        Redis perfectly healthy in a normal 24/7 process.
        """
        await mock_memory_service.add_message(session_id="sess_healthy_1", role="user", content="hello")
        await mock_memory_service.add_message(session_id="sess_healthy_1", role="model", content="hi there")

        assert mock_memory_service._fallback_store.get_history("sess_healthy_1") == []
        assert len(mock_memory_service._fallback_store._sessions) == 0

    @pytest.mark.asyncio
    async def test_add_message_falls_back_to_in_memory_store_when_redis_write_fails(self) -> None:
        """A message must still be preserved in the fallback store when Redis is
        configured but the write itself fails -- this IS the "genuinely degraded" path
        that must still mirror, so a real Redis blip does not silently drop a turn."""
        # `spec=[...]` means `hasattr(failing_client, "pipeline")` is False, exactly
        # like the real `redis.asyncio` client objects this service is written against
        # when they don't support pipelining, so `add_message` takes its plain
        # rpush-then-expire branch and hits the `rpush` failure directly.
        failing_client = AsyncMock(spec=["rpush", "expire"])
        failing_client.rpush.side_effect = ConnectionError("Redis connection refused")

        service = RedisMemoryService()
        service._redis_client = failing_client

        await service.add_message(session_id="sess_degraded_1", role="user", content="hello")

        history = service._fallback_store.get_history("sess_degraded_1")
        assert len(history) == 1
        assert history[0]["content"] == "hello"

    @pytest.mark.asyncio
    async def test_fallback_store_stays_bounded_across_many_sessions_with_healthy_redis(self) -> None:
        """`ensure_session_owner`'s deliberate owner-mirror (unchanged by this fix --
        see its own docstring) is the ONE write that still lands in the fallback store
        while Redis is fully healthy, so it is the path that must prove the TTL/LRU
        bound actually holds: many distinct sessions under a genuine sustained outage
        (or, as here, just many real users) must never grow the fallback store past its
        configured cap.
        """

        class _AlwaysCreatesOwnerRedisStub:
            """Minimal Redis stand-in where `SET ... NX` always reports success, as if
            every session_id presented were brand new -- worst case for growth."""

            async def set(self, key: str, value: str, nx: bool = True, ex: Optional[int] = None) -> bool:
                return True

            async def ping(self) -> bool:
                return True

        cap = 5
        service = RedisMemoryService(fallback_max_sessions=cap)
        service._redis_client = _AlwaysCreatesOwnerRedisStub()

        for i in range(cap * 4):
            token = await service.ensure_session_owner(f"sess-bounded-{i}")
            assert token is not None  # every call above is a "brand new" session_id

        assert len(service._fallback_store._sessions) <= cap, (
            f"fallback store grew to {len(service._fallback_store._sessions)} entries, "
            f"exceeding its configured cap of {cap}."
        )


# ==============================================================================
# Knowledge Base Service Tests
# ==============================================================================

class TestKnowledgeBaseService:
    """Test suite for external Knowledge Base fetching, caching, and no-fallback behavior."""

    def test_knowledge_base_default_init(self) -> None:
        """Verifies KnowledgeBaseService initialization with default configuration."""
        service = KnowledgeBaseService()
        assert len(service._cache) == 0

    def test_knowledge_base_custom_init(self) -> None:
        """Verifies KnowledgeBaseService initialization with custom portfolio URL."""
        service = KnowledgeBaseService(portfolio_url="https://example.com/portfolio-context.md")
        assert service.portfolio_url == "https://example.com/portfolio-context.md"

    @pytest.mark.asyncio
    async def test_knowledge_base_fetches_store_policies_from_django(self) -> None:
        """Verifies fetching store policies from Django internal endpoint."""
        def _handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={"content": "# Store Policies\nShipping & Payment info.", "etag": '"v1"'},
                headers={"ETag": '"v1"'},
            )

        django = DjangoAPIService(base_url="http://test-django:8000", internal_secret="test-secret")
        django._client = httpx.AsyncClient(
            base_url="http://test-django:8000",
            headers=django._headers,
            transport=httpx.MockTransport(_handler),
        )
        service = KnowledgeBaseService(django_service=django)
        content = await service.get_ecommerce_context()

        assert content == "# Store Policies\nShipping & Payment info."
        await django.close()

    @pytest.mark.asyncio
    async def test_knowledge_base_caching_and_ttl(self) -> None:
        """Verifies that fetched policies are cached in-memory and cleared cleanly."""
        calls = 0

        def _handler(request: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            return httpx.Response(200, json={"content": "Cached policies"}, headers={"ETag": '"e1"'})

        django = DjangoAPIService(base_url="http://test-django:8000", internal_secret="test-secret")
        django._client = httpx.AsyncClient(
            base_url="http://test-django:8000",
            headers=django._headers,
            transport=httpx.MockTransport(_handler),
        )
        service = KnowledgeBaseService(django_service=django, ecommerce_ttl_seconds=60.0)
        service.clear_cache()
        assert len(service._cache) == 0

        content1 = await service.get_ecommerce_context()
        assert len(service._cache) == 1
        assert "ecommerce_policies" in service._cache

        content2 = await service.get_ecommerce_context()
        assert content1 == content2
        assert calls == 1

        service.clear_cache()
        assert len(service._cache) == 0
        await django.close()

    @pytest.mark.asyncio
    async def test_knowledge_base_returns_none_when_django_unreachable(self) -> None:
        """Verifies that unreachable Django returns None with zero hardcoded fallback."""
        def _handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("unreachable")

        django = DjangoAPIService(base_url="http://test-django:8000", internal_secret="test-secret")
        django._client = httpx.AsyncClient(
            base_url="http://test-django:8000",
            headers=django._headers,
            transport=httpx.MockTransport(_handler),
        )
        service = KnowledgeBaseService(django_service=django)
        assert await service.get_ecommerce_context() is None
        await django.close()

    def test_get_knowledge_base_service_singleton(self) -> None:
        """Verifies singleton getter returns consistent instance."""
        from app.services.knowledge_base import get_knowledge_base_service
        s1 = get_knowledge_base_service()
        s2 = get_knowledge_base_service()
        assert s1 is s2


# ==============================================================================
# Mock Fallback Toggle & Anti-Fabrication Tests
# ==============================================================================

class TestMockFallbackToggle:
    """Verifies that ENABLE_MOCK_FALLBACK controls structured error responses vs synthetic fixtures."""

    @pytest.mark.asyncio
    async def test_django_api_methods_return_structured_errors_when_mock_fallback_disabled(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Verifies that all DjangoAPIService internal methods return structured errors when ENABLE_MOCK_FALLBACK=False."""
        from app.core.config import settings

        monkeypatch.setattr(settings, "ENABLE_MOCK_FALLBACK", False)
        service = DjangoAPIService(base_url="http://127.0.0.1:9")  # Unreachable port

        # 1. search_catalog
        from app.services.django_api import DjangoCatalogError

        with pytest.raises(DjangoCatalogError):
            await service.search_catalog(query="headphones")

        # 2. get_catalog_item
        res_item = await service.get_catalog_item(item_id=1)
        assert res_item["status"] == "error"
        assert "unavailable" in res_item["error"]

        # 3. query_sales_analytics
        res_sales = await service.query_sales_analytics()
        assert res_sales["status"] == "error"
        assert res_sales["breakdown"] == []

        # 4. get_inventory_health
        res_inv = await service.get_inventory_health()
        assert res_inv["status"] == "error"
        assert res_inv["items"] == []

        # 5. get_product_profitability
        res_prof = await service.get_product_profitability()
        assert res_prof["status"] == "error"
        assert res_prof["ranking"] == []

        # 6. get_funnel_and_cart_metrics
        res_funnel = await service.get_funnel_and_cart_metrics()
        assert res_funnel["status"] == "error"
        assert res_funnel["top_abandoned_products"] == []

        # 7. get_customer_reviews_summary
        res_rev = await service.get_customer_reviews_summary()
        assert res_rev["status"] == "error"
        assert res_rev["total_reviews"] == 0

        # 8. get_customer_segmentation
        res_seg = await service.get_customer_segmentation()
        assert res_seg["status"] == "error"
        assert res_seg["total_customers"] == 0

        # 9. semantic_catalog_search
        res_sem = await service.semantic_catalog_search(query="cloud")
        assert res_sem["status"] == "error"
        assert res_sem["items"] == []

        # 10. execute_raw_sql_sandbox
        res_sql = await service.execute_raw_sql_sandbox(sql_query="SELECT * FROM items")
        assert res_sql["status"] == "error"
        assert res_sql["data"] == []

        # 11. vector_search
        res_vec = await service.vector_search(query_vector=[0.1] * 768, query_text="fastapi")
        assert res_vec["status"] == "error"
        assert res_vec["items"] == []

        # 12. find_similar_products
        res_sim = await service.find_similar_products(item_id=1)
        assert res_sim["status"] == "error"
        assert res_sim["items"] == []

        # 13. get_pending_embeddings
        res_pend = await service.get_pending_embeddings()
        assert res_pend["status"] == "error"
        assert res_pend["tasks"] == []

        # 14. upsert_embedding
        res_upsert = await service.upsert_embedding(
            item_id=1, task_id="t1", vector=[0.1] * 768, content_hash="hash1", model_name="text-embedding-004"
        )
        assert res_upsert["status"] == "error"

        # 15. mark_embedding_error
        res_mark = await service.mark_embedding_error(task_id="t1", error="test error")
        assert res_mark["status"] == "error"

        # 16. verify_items
        res_ver = await service.verify_items(item_ids=[1, 2])
        assert res_ver["status"] == "error"
        assert res_ver["items"] == []

        # 17. get_catalog_facets
        res_fac = await service.get_catalog_facets()
        assert res_fac["status"] == "error"

        # 18. legacy_lexical_search
        res_lex = await service.legacy_lexical_search(query="fastapi")
        assert res_lex["status"] == "error"
        assert res_lex["items"] == []

        # 19. query_analytics
        res_an = await service.query_analytics()
        assert res_an["status"] == "error"

    @pytest.mark.asyncio
    async def test_analytics_agent_anti_fabrication_prompt_and_error_context(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Verifies AnalyticsAgent includes Rule 7 in system prompt and formats error context."""
        from app.agents.analytics import AnalyticsAgent
        from app.core.config import settings
        from app.schemas.payload import ChatRequest

        monkeypatch.setattr(settings, "ENABLE_MOCK_FALLBACK", False)
        agent = AnalyticsAgent(django_service=DjangoAPIService(base_url="http://127.0.0.1:9"))

        # Check system prompt
        req = ChatRequest(agent_id="analytics", session_id="s1", message="Ventas de este mes")
        prompt = await agent.get_system_instruction(req)
        assert "7. DATA AVAILABILITY & ANTI-FABRICATION" in prompt
        assert "DO NOT fabricate numbers" in prompt

        # Check context augmentation contains error state
        context = await agent.get_context_augmentation(req)
        assert context is not None
        assert "error" in context

    @pytest.mark.asyncio
    async def test_ecommerce_agent_anti_fabrication_prompt_and_fallback_guard(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Verifies EcommerceAgent includes Rule 4 in prompt and guards Stage 3 fallback catalog."""
        from app.agents.ecommerce import EcommerceAgent
        from app.core.config import settings
        from app.schemas.payload import ChatRequest

        monkeypatch.setattr(settings, "ENABLE_MOCK_FALLBACK", False)
        agent = EcommerceAgent()
        agent.django_service = DjangoAPIService(base_url="http://127.0.0.1:9")

        # Check system prompt
        req = ChatRequest(agent_id="ecommerce", session_id="s2", message="Quisiera el producto SuperZapatos")
        prompt = await agent.get_system_instruction(req)
        assert "4. CATALOG & POLICIES UNAVAILABLE — ANTI-FABRICATION" in prompt
        assert "NEVER fabricate products" in prompt

        # Check context augmentation does not inject synthetic products
        context = await agent.get_context_augmentation(req)
        assert context is not None
        assert "No products currently available" not in context
        assert "[Business Policies Status]: unavailable" in context
        assert "5. UNTRUSTED TOOL OUTPUT (ANTI-PROMPT-INJECTION)" in prompt


# ==============================================================================
# Step 4 Regression & Gap Coverage: TimeoutError, OpenRouter, Memory Edge Cases
# ==============================================================================

class TestLLMTimeoutAndOpenRouterFallback:
    """Covers bare TimeoutError retry and OpenRouter chat fallback paths."""

    @pytest.mark.asyncio
    async def test_llm_client_retries_bare_asyncio_timeout_error(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Regression: asyncio.timeout raises TimeoutError('') with empty str()."""
        mock_client = MagicMock()
        mock_client.aio = MagicMock()
        mock_client.aio.models = MagicMock()
        mock_client.aio.models.generate_content = AsyncMock(
            side_effect=[TimeoutError(), MockGenAIResponse("Recovered after timeout")],
        )
        mock_sleep = AsyncMock()
        monkeypatch.setattr("app.services.llm_client.asyncio.sleep", mock_sleep)

        service = LLMClientService(api_key="AIzaSyA1234567890abcdefghijklmnopqrstuv")
        service._client = mock_client

        result = await service.generate_content(contents="Hello after timeout")

        assert result == "Recovered after timeout"
        assert mock_client.aio.models.generate_content.call_count == 2
        assert mock_sleep.await_count == 1

    @pytest.mark.asyncio
    async def test_generate_content_stream_enforces_timeout(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Regression: stalled async stream must honor self.timeout and fall back cleanly."""
        async def _stalled_stream(*args: Any, **kwargs: Any) -> AsyncGenerator[Any, None]:
            await asyncio.sleep(5)
            yield MockGenAIResponse("never reached")

        mock_client = MagicMock()
        mock_client.aio = MagicMock()
        mock_client.aio.models = MagicMock()
        mock_client.aio.models.generate_content_stream = MagicMock(
            side_effect=lambda **kwargs: _stalled_stream()
        )
        monkeypatch.setattr(settings, "OPENROUTER_API_KEY", "")

        service = LLMClientService(api_key="AIzaSyA1234567890abcdefghijklmnopqrstuv")
        service._client = mock_client
        service.timeout = 0.05
        service.max_retries = 1

        async def _collect() -> str:
            chunks: list[str] = []
            async for chunk in service.generate_content_stream(contents="Hello stalled stream"):
                chunks.append(chunk)
            return "".join(chunks)

        result = await asyncio.wait_for(_collect(), timeout=3.0)
        assert "contingency mode" in result.lower() or "gateway" in result.lower()
        assert mock_client.aio.models.generate_content_stream.call_count >= 1

    def test_to_openai_messages_translates_gemini_roles_and_system(self) -> None:
        """Maps system_instruction and model->assistant while skipping non-text parts."""
        contents = [
            {"role": "user", "parts": [{"text": "Hola"}]},
            {"role": "model", "parts": [{"function_call": {"name": "search", "args": {}}}]},
            {"role": "model", "parts": [{"text": "Encontré resultados"}]},
        ]
        messages = LLMClientService._to_openai_messages(
            contents, system_instruction="Eres un asistente útil.",
        )
        assert messages == [
            {"role": "system", "content": "Eres un asistente útil."},
            {"role": "user", "content": "Hola"},
            {"role": "assistant", "content": "Encontré resultados"},
        ]

    @pytest.mark.asyncio
    async def test_try_openrouter_fallback_noop_without_api_key(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Without OPENROUTER_API_KEY configured, fallback returns None immediately."""
        monkeypatch.setattr(settings, "OPENROUTER_API_KEY", "")
        service = LLMClientService()
        assert await service._try_openrouter_fallback("Hola") is None

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "status_code,json_body,expected",
        [
            (200, {"choices": [{"message": {"content": "OpenRouter answer"}}]}, "OpenRouter answer"),
            (500, {"error": "upstream down"}, None),
            (200, {"choices": []}, None),
        ],
        ids=["success", "http-500", "empty-choices"],
    )
    async def test_try_openrouter_fallback_success_and_error_paths(
        self,
        monkeypatch: pytest.MonkeyPatch,
        status_code: int,
        json_body: dict[str, Any],
        expected: Optional[str],
    ) -> None:
        """Covers 200 OK, HTTP error, and empty choices via httpx.MockTransport."""
        monkeypatch.setattr(settings, "OPENROUTER_API_KEY", "sk-or-test")
        transport = httpx.MockTransport(
            lambda request: httpx.Response(status_code=status_code, json=json_body)
        )
        real_async_client = httpx.AsyncClient

        def _transport_client(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
            kwargs["transport"] = transport
            return real_async_client(*args, **kwargs)

        monkeypatch.setattr("app.services.llm_client.httpx.AsyncClient", _transport_client)

        service = LLMClientService()
        result = await service._try_openrouter_fallback("Hola", system_instruction="sys")
        assert result == expected

    @pytest.mark.asyncio
    async def test_generate_content_falls_back_to_openrouter_when_gemini_exhausted(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """When all Gemini candidates fail, OpenRouter fallback serves the answer."""
        monkeypatch.setattr(settings, "OPENROUTER_API_KEY", "sk-or-test")
        mock_client = MagicMock()
        mock_client.aio = MagicMock()
        mock_client.aio.models = MagicMock()
        mock_client.aio.models.generate_content = AsyncMock(
            side_effect=Exception("400 INVALID_ARGUMENT"),
        )
        monkeypatch.setattr("app.services.llm_client.asyncio.sleep", AsyncMock())

        service = LLMClientService(api_key="AIzaSyA1234567890abcdefghijklmnopqrstuv")
        service._client = mock_client
        monkeypatch.setattr(
            service, "_try_openrouter_fallback", AsyncMock(return_value="Fallback from OpenRouter"),
        )

        result = await service.generate_content(contents="Pregunta")
        assert result == "Fallback from OpenRouter"


class TestMemoryServiceEdgeCases:
    """Covers corrupted Redis payloads, bundled TTL eviction, and concurrent ownership."""

    @pytest.mark.asyncio
    async def test_get_history_handles_corrupted_json_entries_in_redis(
        self, mock_memory_service: RedisMemoryService,
    ) -> None:
        """Malformed JSON rows in Redis are wrapped as raw user text instead of crashing."""
        client = mock_memory_service._redis_client
        assert client is not None
        client.store["gateway:session:sess_corrupt:messages"] = [
            json.dumps({"role": "user", "content": "valid message", "agent_id": None}),
            "{not-json",
        ]

        history = await mock_memory_service.get_history("sess_corrupt", limit=10)
        assert len(history) == 2
        assert history[0]["content"] == "valid message"
        assert history[1] == {"role": "user", "content": "{not-json", "timestamp": ""}

    def test_in_memory_fallback_store_evicts_history_and_owner_together_on_ttl(self) -> None:
        """Message history and ownership record share one TTLCache entry and expire together."""
        from cachetools import TTLCache
        from app.services.memory import InMemoryFallbackStore

        now = 100.0
        store = InMemoryFallbackStore(max_items_per_session=2, max_sessions=10, session_ttl_seconds=10.0)
        store._sessions = TTLCache(maxsize=10, ttl=10.0, timer=lambda: now)

        assert store.ensure_owner("sess_ttl", "hash_abc") is True
        store.add_message("sess_ttl", {"role": "user", "content": "m1"})
        store.add_message("sess_ttl", {"role": "model", "content": "m2"})
        store.add_message("sess_ttl", {"role": "user", "content": "m3"})

        assert [m["content"] for m in store.get_history("sess_ttl", limit=10)] == ["m2", "m3"]
        assert store.verify_owner("sess_ttl", "hash_abc") is True

        now += 11.0
        assert store.get_history("sess_ttl", limit=10) == []
        assert store.verify_owner("sess_ttl", "hash_abc") is False

    @pytest.mark.asyncio
    async def test_concurrent_ensure_session_owner_mints_only_one_token(self) -> None:
        """Two concurrent first-use calls for the same session must mint exactly one token."""
        import asyncio

        service = RedisMemoryService()
        token_a, token_b = await asyncio.gather(
            service.ensure_session_owner("sess_race"),
            service.ensure_session_owner("sess_race"),
        )
        minted = [tok for tok in (token_a, token_b) if tok is not None]
        assert len(minted) == 1
        assert len(minted[0]) > 10


class TestCatalogFacetsTTLCache:
    """Covers TTL caching, slicing, copy isolation, expiry, and error non-caching."""

    @pytest.mark.asyncio
    async def test_facets_cache_hit_across_both_category_brand_and_copy_isolation(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from app.services.django_api import clear_facets_cache

        clear_facets_cache()
        monkeypatch.setattr(settings, "CATALOG_FACETS_TTL_SECONDS", 600.0)
        calls: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(request.url.params.get("facet", ""))
            return httpx.Response(
                200,
                json={
                    "status": "success",
                    "facet": "both",
                    "categories": ["Audio", "Accessories"],
                    "brands": ["Sony", "Logitech"],
                },
            )

        service = DjangoAPIService()
        service._client = httpx.AsyncClient(
            base_url=service.base_url,
            headers=service._headers,
            transport=httpx.MockTransport(handler),
        )
        try:
            first = await service.get_catalog_facets(facet="both")
            first["categories"].append("Mutated")
            second = await service.get_catalog_facets(facet="both")
            cat_only = await service.get_catalog_facets(facet="category")
            brand_only = await service.get_catalog_facets(facet="brand")
        finally:
            await service.close()

        assert calls == ["both"]
        assert second["categories"] == ["Audio", "Accessories"]
        assert cat_only == {"status": "success", "facet": "category", "categories": ["Audio", "Accessories"]}
        assert brand_only == {"status": "success", "facet": "brand", "brands": ["Sony", "Logitech"]}

    @pytest.mark.asyncio
    async def test_facets_cache_refetches_after_ttl_expiry_and_never_caches_errors(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        import app.services.django_api as django_api_module
        from app.services.django_api import clear_facets_cache

        clear_facets_cache()
        monkeypatch.setattr(settings, "CATALOG_FACETS_TTL_SECONDS", 60.0)
        monkeypatch.setattr(settings, "ENABLE_MOCK_FALLBACK", False)
        now = 100.0
        monkeypatch.setattr(django_api_module.time, "monotonic", lambda: now)

        responses = [
            httpx.Response(500, json={"status": "error", "error": "boom"}),
            httpx.Response(200, json={"status": "success", "facet": "both", "categories": ["Audio"], "brands": ["Sony"]}),
            httpx.Response(200, json={"status": "success", "facet": "both", "categories": ["Gaming"], "brands": ["Nintendo"]}),
        ]
        call_count = 0

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal call_count
            resp = responses[call_count]
            call_count += 1
            return resp

        service = DjangoAPIService()
        service._client = httpx.AsyncClient(
            base_url=service.base_url,
            headers=service._headers,
            transport=httpx.MockTransport(handler),
        )
        try:
            err = await service.get_catalog_facets(facet="both")
            assert err["status"] == "error"

            ok_1 = await service.get_catalog_facets(facet="both")
            assert ok_1["categories"] == ["Audio"]

            now += 61.0
            ok_2 = await service.get_catalog_facets(facet="both")
            assert ok_2["categories"] == ["Gaming"]
        finally:
            await service.close()

        assert call_count == 3


class TestSearchCatalogAndLexicalFallback:
    """Covers search_catalog empty 200 vs DjangoCatalogError and lexical REST fallback forwarding."""

    @pytest.mark.asyncio
    async def test_search_catalog_returns_empty_on_http_200_and_raises_on_500_when_mock_disabled(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from app.services.django_api import DjangoCatalogError

        monkeypatch.setattr(settings, "ENABLE_MOCK_FALLBACK", False)

        def empty_200(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"items": []})

        def server_500(request: httpx.Request) -> httpx.Response:
            return httpx.Response(500, json={"detail": "db error"})

        service = DjangoAPIService()
        service._client = httpx.AsyncClient(
            base_url=service.base_url, headers=service._headers, transport=httpx.MockTransport(empty_200),
        )
        try:
            assert await service.search_catalog(query="nothing") == []
        finally:
            await service.close()

        service_500 = DjangoAPIService()
        service_500._client = httpx.AsyncClient(
            base_url=service_500.base_url, headers=service_500._headers, transport=httpx.MockTransport(server_500),
        )
        try:
            with pytest.raises(DjangoCatalogError):
                await service_500.search_catalog(query="anything")
        finally:
            await service_500.close()

    @pytest.mark.asyncio
    async def test_legacy_lexical_search_rest_fallback_forwards_filters_and_expanded_limit(self) -> None:
        captured_params: dict[str, str] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/api/v1/internal/catalog/semantic-search/":
                return httpx.Response(503, json={"detail": "pgvector down"})
            captured_params.update(dict(request.url.params))
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "id": 3,
                            "title": "Logitech MX Master 3S Wireless Mouse",
                            "slug": "logitech-mx-master-3s-wireless-mouse",
                            "price": 99.99,
                            "stock": 42,
                            "brand": "Logitech",
                            "category": "Accessories",
                        }
                    ]
                },
            )

        service = DjangoAPIService()
        service._client = httpx.AsyncClient(
            base_url=service.base_url, headers=service._headers, transport=httpx.MockTransport(handler),
        )
        try:
            result = await service.legacy_lexical_search(
                query="mouse",
                top_k=8,
                min_price=50.0,
                max_price=150.0,
                brand="Logitech",
                in_stock_only=True,
            )
        finally:
            await service.close()

        assert result["status"] == "success"
        assert captured_params["limit"] == "50"
        assert captured_params["min_price"] == "50.0"
        assert captured_params["max_price"] == "150.0"
        assert captured_params["brand"] == "Logitech"
        assert captured_params["in_stock_only"].lower() == "true"


class TestSqlSandboxHardening:
    """Covers Tier-1 SQL pre-check hardening in execute_raw_sql_sandbox."""

    @pytest.mark.parametrize(
        "bad_sql",
        [
            "SELECT 1; SELECT 2",
            "SELECT 1 -- comment",
            "SELECT /* inline */ 1",
            "SHOW TABLES",
            "EXPLAIN SELECT 1",
        ],
    )
    @pytest.mark.asyncio
    async def test_rejects_unsafe_or_non_select_sql(self, bad_sql: str) -> None:
        service = DjangoAPIService()
        res = await service.execute_raw_sql_sandbox(sql_query=bad_sql)
        assert res["status"] == "error"
        assert "Safety violation" in res.get("error", "")

    @pytest.mark.parametrize(
        "safe_sql",
        [
            "SELECT 1;",
            "WITH cte AS (SELECT 1) SELECT * FROM cte",
        ],
    )
    @pytest.mark.asyncio
    async def test_allows_single_select_and_with_cte(self, safe_sql: str) -> None:
        captured: list[dict[str, Any]] = []

        def handler(request: httpx.Request) -> httpx.Response:
            assert request.url.path == "/api/v1/internal/query/raw-read/"
            captured.append(json.loads(request.content.decode("utf-8")))
            return httpx.Response(
                200,
                json={"status": "success", "columns": ["value"], "data": [[1]], "rows_returned": 1},
            )

        service = DjangoAPIService()
        service._client = httpx.AsyncClient(
            base_url=service.base_url,
            headers=service._headers,
            transport=httpx.MockTransport(handler),
        )
        try:
            res = await service.execute_raw_sql_sandbox(sql_query=safe_sql)
        finally:
            await service.close()

        assert res["status"] == "success"
        assert captured == [{"sql_query": safe_sql, "max_rows": 50}]


class TestPublicProductReviewsTool:
    """Covers get_product_reviews forcing user_token=None and stripping critical_alerts."""

    @pytest.mark.asyncio
    async def test_get_product_reviews_strips_critical_alerts_and_drops_user_token(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        captured_kwargs: dict[str, Any] = {}

        class _StubDjango:
            async def get_customer_reviews_summary(self, **kwargs: Any) -> dict[str, Any]:
                captured_kwargs.update(kwargs)
                return {
                    "status": "success",
                    "average_rating": 4.7,
                    "total_reviews": 12,
                    "critical_alerts": ["INTERNAL ESCALATION ONLY"],
                }

        monkeypatch.setattr("app.agents.tools.get_django_api_service", lambda: _StubDjango())

        result = await execute_tool(
            "get_product_reviews",
            {"product_id": 1, "sentiment": "all"},
            user_token="secret-staff-jwt",
            allowed_tools={"get_product_reviews"},
        )

        assert captured_kwargs["user_token"] is None
        assert result["status"] == "success"
        assert result["average_rating"] == 4.7
        assert "critical_alerts" not in result


class TestBrowseCatalogTool:
    """Covers browse_catalog filtering, price sorting, and DjangoCatalogError handling."""

    @pytest.mark.asyncio
    async def test_browse_catalog_filters_and_sorts_by_price_asc(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        class _StubDjango:
            async def search_catalog(self, **kwargs: Any) -> list[dict[str, Any]]:
                return [
                    {"id": 7, "title": "Console", "brand": "Nintendo", "category": "Gaming", "price": 349.99, "stock": 12},
                    {"id": 15, "title": "Pro Controller", "brand": "Nintendo", "category": "Gaming", "price": 69.99, "stock": 16},
                    {"id": 99, "title": "OOS Pad", "brand": "Nintendo", "category": "Gaming", "price": 19.99, "stock": 0},
                    {"id": 11, "title": "DualSense", "brand": "Sony", "category": "Gaming", "price": 69.99, "stock": 35},
                ]

        monkeypatch.setattr("app.agents.tools.get_django_api_service", lambda: _StubDjango())

        result = await execute_tool(
            "browse_catalog",
            {"category": "Gaming", "brand": "Nintendo", "in_stock_only": True, "sort_by": "price_asc", "limit": 5},
            allowed_tools={"browse_catalog"},
        )

        assert result["status"] == "success"
        assert result["engine"] == "catalog_browse"
        assert [item["id"] for item in result["items"]] == [15, 7]

    @pytest.mark.asyncio
    async def test_browse_catalog_returns_error_on_django_catalog_error(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from app.services.django_api import DjangoCatalogError

        class _DownDjango:
            async def search_catalog(self, **kwargs: Any) -> list[dict[str, Any]]:
                raise DjangoCatalogError("catalog unreachable")

        monkeypatch.setattr("app.agents.tools.get_django_api_service", lambda: _DownDjango())

        result = await execute_tool(
            "browse_catalog",
            {"limit": 3},
            allowed_tools={"browse_catalog"},
        )

        assert result["status"] == "error"
        assert result["items"] == []
        assert "catalog unreachable" in result["error"]
