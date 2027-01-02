"""Deterministic cross-repo API contract tests for Chatbot-Engine-Gateway.

Locks down the wire shapes shared between this Gateway, `ecommerce_Django`,
`Portfolio`, and the embedded `chat-widget.js` without any live network calls.
"""

import json
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Any

import httpx
import pytest
from app.agents.base import BaseAgent, EventSink
from app.agents.dispatcher import AgentDispatcher
from app.api.v1 import chat as chat_module
from app.api.v1 import internal_embeddings as embeddings_router
from app.core.config import settings
from app.schemas.payload import ChatRequest, ChatResponse
from app.services.catalog_search import _SEARCH_OUTCOME_COUNTS
from app.services.django_api import DjangoAPIService
from app.services.embeddings import EmbeddingServiceError
from app.services.llm_client import LLMRateLimitError, LLMTimeoutError
from app.services.memory import RedisMemoryService
from fastapi import status
from fastapi.testclient import TestClient

from tests.conftest import EMBEDDING_DIM, TEST_DJANGO_BACKEND_URL, TEST_INTERNAL_SECRET, deterministic_vector

CHAT_STREAM_URL = f"{settings.API_V1_STR}/chat/stream"
AGENTS_URL = f"{settings.API_V1_STR}/chat/agents"
WAKE_URL = f"{settings.API_V1_STR}/internal/embeddings/wake"
PROCESS_PENDING_URL = f"{settings.API_V1_STR}/internal/embeddings/process-pending"
EMBEDDINGS_STATUS_URL = f"{settings.API_V1_STR}/internal/embeddings/status"
SEARCH_STATS_URL = f"{settings.API_V1_STR}/internal/search/stats"
INTERNAL_HEADERS = {"X-Internal-Secret": TEST_INTERNAL_SECRET}
REQUIRED_FIXTURE_KEYS = {"id", "title", "slug", "price", "stock", "brand", "category"}
CATALOG_FIXTURE_PATH = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "catalog_fixture.json"


class _ContractStreamAgent(BaseAgent):
    """Scripted agent emitting tool_start -> tool_end -> tokens or a configured error."""

    def __init__(self, error_to_raise: Exception | None = None) -> None:
        super().__init__(
            agent_id="ecommerce",
            name="Contract Ecommerce Agent",
            description="Deterministic agent for SSE contract tests.",
            capabilities=["catalog_search"],
        )
        self._error_to_raise = error_to_raise

    async def process(self, request: ChatRequest) -> ChatResponse:
        return ChatResponse(agent_id=self.agent_id, session_id=request.session_id, message="ok")

    async def process_stream(
        self,
        request: ChatRequest,
        *,
        event_sink: EventSink | None = None,
    ) -> AsyncGenerator[str, None]:
        if event_sink is not None:
            await event_sink("tool_start", {"tool": "semantic_catalog_search", "label": "Searching catalog..."})
            await event_sink("tool_end", {"tool": "semantic_catalog_search", "ok": True})
        if self._error_to_raise is not None:
            raise self._error_to_raise
        for token in ("Hello ", "world"):
            yield token


class _StubEmbeddingService:
    """Deterministic embedding double recording calls for internal endpoint contracts."""

    is_available = True

    async def embed_document(self, text: str) -> list[float]:
        if "POISON" in text:
            raise EmbeddingServiceError("poisoned text")
        return deterministic_vector(EMBEDDING_DIM)


class _StubDjangoOutbox:
    """Minimal Django outbox double for internal embeddings endpoint contracts."""

    def __init__(self) -> None:
        self.tasks = [
            {"task_id": "t_1", "item_id": 1, "text": "Sony WH-1000XM5 Wireless Noise-Canceling Headphones", "content_hash": "sha256:1"},
            {"task_id": "t_2", "item_id": 2, "text": "POISON record", "content_hash": "sha256:2"},
        ]

    async def get_pending_embeddings(self, limit: int = 20) -> dict[str, Any]:
        return {"status": "success", "count": len(self.tasks), "tasks": list(self.tasks)}

    async def upsert_embedding(self, **kwargs: Any) -> dict[str, Any]:
        return {"status": "success", "task_id": kwargs["task_id"], "item_id": kwargs["item_id"], "dimensions": EMBEDDING_DIM}

    async def mark_embedding_error(self, task_id: str, error: str) -> dict[str, Any]:
        return {"status": "success", "task_id": task_id, "marked": "error"}


def _parse_sse_frames(raw_body: str) -> list[dict[str, Any]]:
    frames: list[dict[str, Any]] = []
    for block in raw_body.split("\n\n"):
        block = block.strip("\n")
        if not block:
            continue
        event_name: str | None = None
        data_lines: list[str] = []
        for line in block.split("\n"):
            if line.startswith("event:"):
                event_name = line[len("event:") :].strip()
            elif line.startswith("data:"):
                data_lines.append(line[len("data:") :].strip())
        frames.append({"event": event_name, "data": "\n".join(data_lines)})
    return frames


def _install_contract_dispatcher(monkeypatch: pytest.MonkeyPatch, agent: BaseAgent) -> None:
    dispatcher = AgentDispatcher()
    dispatcher.register(agent.agent_id, agent)
    monkeypatch.setattr(chat_module, "get_agent_dispatcher", lambda: dispatcher)


class TestPublicAndStreamContracts:
    """Locks public JSON and SSE wire contracts consumed by frontend widgets."""

    def test_sse_stream_exact_frame_sequence(
        self,
        sync_client: TestClient,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(settings, "RATE_LIMIT_CHAT_PER_MINUTE", 100_000)
        monkeypatch.setattr(settings, "RATE_LIMIT_CHAT_PER_MINUTE_PER_IP", 100_000)
        _install_contract_dispatcher(monkeypatch, _ContractStreamAgent())

        response = sync_client.post(
            CHAT_STREAM_URL,
            json={"agent_id": "ecommerce", "session_id": "sess_contract_1", "message": "hello", "stream": True},
        )
        assert response.status_code == status.HTTP_200_OK
        assert response.headers["content-type"].startswith("text/event-stream")

        frames = _parse_sse_frames(response.text)
        assert [frame["event"] for frame in frames] == ["tool_start", "tool_end", None, None, None, None]

        start_payload = json.loads(frames[0]["data"])
        assert {"tool", "label", "agent_id", "session_id"} <= set(start_payload.keys())
        assert start_payload["tool"] == "semantic_catalog_search"

        end_payload = json.loads(frames[1]["data"])
        assert {"tool", "ok", "agent_id", "session_id"} <= set(end_payload.keys())
        assert end_payload["ok"] is True

        token_1 = json.loads(frames[2]["data"])
        token_2 = json.loads(frames[3]["data"])
        for chunk, expected_text in ((token_1, "Hello "), (token_2, "world")):
            assert set(chunk.keys()) == {"token", "agent_id", "session_id", "done", "metadata"}
            assert chunk["token"] == expected_text
            assert chunk["done"] is False
            assert chunk["metadata"] is None

        closing = json.loads(frames[4]["data"])
        assert set(closing.keys()) == {"token", "agent_id", "session_id", "done", "metadata"}
        assert closing["token"] == ""
        assert closing["done"] is True
        assert set(closing["metadata"].keys()) == {"total_tokens_yielded", "latency_ms", "agent_name"}
        assert closing["metadata"]["total_tokens_yielded"] == 2
        assert frames[5]["data"] == "[DONE]"

    @pytest.mark.parametrize(
        ("error", "expected_status"),
        [
            (LLMRateLimitError("quota exceeded"), 429),
            (LLMTimeoutError("provider timeout"), 504),
            (RuntimeError("unexpected failure"), 500),
        ],
    )
    def test_sse_mid_stream_error_event_contract(
        self,
        sync_client: TestClient,
        monkeypatch: pytest.MonkeyPatch,
        error: Exception,
        expected_status: int,
    ) -> None:
        monkeypatch.setattr(settings, "RATE_LIMIT_CHAT_PER_MINUTE", 100_000)
        monkeypatch.setattr(settings, "RATE_LIMIT_CHAT_PER_MINUTE_PER_IP", 100_000)
        _install_contract_dispatcher(monkeypatch, _ContractStreamAgent(error_to_raise=error))

        response = sync_client.post(
            CHAT_STREAM_URL,
            json={"agent_id": "ecommerce", "session_id": "sess_contract_err", "message": "boom", "stream": True},
        )
        assert response.status_code == status.HTTP_200_OK
        frames = _parse_sse_frames(response.text)
        assert frames[-1]["event"] == "error"
        payload = json.loads(frames[-1]["data"])
        assert set(payload.keys()) == {"error", "status_code", "done"}
        assert payload["status_code"] == expected_status
        assert payload["done"] is True

    def test_agents_list_contract(self, sync_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
        _install_contract_dispatcher(monkeypatch, _ContractStreamAgent())
        response = sync_client.get(AGENTS_URL)
        assert response.status_code == status.HTTP_200_OK
        body = response.json()
        assert set(body.keys()) == {"agents"}
        assert len(body["agents"]) == 1
        assert set(body["agents"][0].keys()) == {"agent_id", "name", "description", "capabilities"}

    def test_ping_and_health_superficial_contract(self, sync_client: TestClient) -> None:
        ping_resp = sync_client.get("/ping")
        assert ping_resp.status_code == status.HTTP_200_OK
        assert ping_resp.json() == {"ping": "pong"}

        health_resp = sync_client.get("/health")
        assert health_resp.status_code == status.HTTP_200_OK
        data = health_resp.json()
        assert set(data.keys()) == {
            "status",
            "app_name",
            "environment",
            "version",
            "redis_healthy",
            "django_healthy",
            "gemini_configured",
        }
        assert data["status"] == "ok"
        assert data["redis_healthy"] is None
        assert data["django_healthy"] is None
        assert data["gemini_configured"] is None

    @pytest.mark.parametrize(
        ("redis_ok", "django_ok", "gemini_key", "expected_status"),
        [
            (True, True, "configured-key", "ok"),
            (False, True, "configured-key", "degraded"),
            (True, False, "configured-key", "degraded"),
            (True, True, "", "degraded"),
        ],
    )
    def test_health_details_strict_and_contract(
        self,
        sync_client: TestClient,
        monkeypatch: pytest.MonkeyPatch,
        redis_ok: bool,
        django_ok: bool,
        gemini_key: str,
        expected_status: str,
    ) -> None:
        async def _fake_redis_health(self: RedisMemoryService) -> bool:
            return redis_ok

        async def _fake_django_health(self: DjangoAPIService) -> bool:
            return django_ok

        monkeypatch.setattr(RedisMemoryService, "health_check", _fake_redis_health)
        monkeypatch.setattr(DjangoAPIService, "health_check", _fake_django_health)
        monkeypatch.setattr(settings, "GEMINI_API_KEY", gemini_key)

        response = sync_client.get("/health/details")
        assert response.status_code == status.HTTP_200_OK
        data = response.json()
        assert data["status"] == expected_status
        assert data["redis_healthy"] is redis_ok
        assert data["django_healthy"] is django_ok
        assert data["gemini_configured"] is bool(gemini_key)


class TestInternalEndpointContracts:
    """Locks secret enforcement and JSON shapes for /api/v1/internal/* routes."""

    @pytest.mark.parametrize(
        ("method", "url"),
        [
            ("POST", WAKE_URL),
            ("POST", PROCESS_PENDING_URL),
            ("GET", EMBEDDINGS_STATUS_URL),
            ("GET", SEARCH_STATS_URL),
        ],
    )
    def test_internal_routes_reject_missing_secret_with_401(
        self,
        sync_client: TestClient,
        method: str,
        url: str,
    ) -> None:
        response = sync_client.request(method, url)
        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    @pytest.mark.parametrize(
        ("method", "url"),
        [
            ("POST", WAKE_URL),
            ("POST", PROCESS_PENDING_URL),
            ("GET", EMBEDDINGS_STATUS_URL),
            ("GET", SEARCH_STATS_URL),
        ],
    )
    def test_internal_routes_reject_invalid_secret_with_401(
        self,
        sync_client: TestClient,
        method: str,
        url: str,
    ) -> None:
        same_length_wrong = "X" * len(TEST_INTERNAL_SECRET)
        response = sync_client.request(method, url, headers={"X-Internal-Secret": same_length_wrong})
        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    def test_internal_embeddings_and_search_stats_shapes(
        self,
        sync_client: TestClient,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        django_outbox = _StubDjangoOutbox()
        embedding_stub = _StubEmbeddingService()
        monkeypatch.setattr(embeddings_router, "get_django_api_service", lambda: django_outbox)
        monkeypatch.setattr(embeddings_router, "get_embedding_service", lambda: embedding_stub)

        wake_resp = sync_client.post(WAKE_URL, headers=INTERNAL_HEADERS)
        assert wake_resp.status_code == status.HTTP_202_ACCEPTED
        assert wake_resp.json() == {"status": "accepted", "queued": True}

        process_resp = sync_client.post(PROCESS_PENDING_URL, headers=INTERNAL_HEADERS)
        assert process_resp.status_code == status.HTTP_200_OK
        process_body = process_resp.json()
        assert set(process_body.keys()) == {"status", "processed", "failed", "total", "elapsed_ms"}
        assert process_body["status"] == "partial"
        assert process_body["processed"] == 1
        assert process_body["failed"] == 1
        assert process_body["total"] == 2

        status_resp = sync_client.get(EMBEDDINGS_STATUS_URL, headers=INTERNAL_HEADERS)
        assert status_resp.status_code == status.HTTP_200_OK
        status_body = status_resp.json()
        assert set(status_body.keys()) == {
            "status",
            "pending",
            "batch_limit",
            "model_name",
            "embedding_service_available",
        }
        assert status_body["status"] == "ok"
        assert status_body["pending"] == 2
        assert status_body["embedding_service_available"] is True

        _SEARCH_OUTCOME_COUNTS.update({"vector_success": 4, "lexical_degraded": 1, "error": 0})
        stats_resp = sync_client.get(SEARCH_STATS_URL, headers=INTERNAL_HEADERS)
        assert stats_resp.status_code == status.HTTP_200_OK
        assert stats_resp.json() == {
            "status": "ok",
            "vector_success": 4,
            "lexical_degraded": 1,
            "error": 0,
            "total": 5,
        }


class TestOutboundDjangoAndFixtureContracts:
    """Verifies outbound wire payloads via httpx.MockTransport and catalog fixture shape."""

    @pytest.mark.asyncio
    async def test_django_outbound_wire_contracts(self) -> None:
        captured: list[dict[str, Any]] = []

        def handler(request: httpx.Request) -> httpx.Response:
            raw_body = request.content.decode("utf-8") if request.content else ""
            captured.append(
                {
                    "method": request.method,
                    "path": request.url.path,
                    "params": dict(request.url.params),
                    "secret": request.headers.get("X-Internal-Secret"),
                    "json": json.loads(raw_body) if raw_body else None,
                }
            )
            if request.url.path == "/api/v1/internal/auth/validate-token/":
                return httpx.Response(
                    200,
                    json={
                        "valid": True,
                        "user": {
                            "id": 7,
                            "username": "staff_user",
                            "is_staff": True,
                            "is_superuser": False,
                        },
                    },
                )
            if request.url.path == "/api/v1/internal/catalog/vector-search/":
                return httpx.Response(
                    200,
                    json={
                        "status": "success",
                        "query": "mouse",
                        "top_k": 3,
                        "count": 1,
                        "engine": "pgvector",
                        "items": [
                            {
                                "id": 3,
                                "title": "Logitech MX Master 3S Wireless Mouse",
                                "slug": "logitech-mx-master-3s-wireless-mouse",
                                "price": 99.99,
                                "stock": 42,
                                "brand": "Logitech",
                                "category": "Accessories",
                                "similarity": 0.94,
                            }
                        ],
                    },
                )
            if request.url.path == "/api/v1/internal/catalog/items/verify/":
                return httpx.Response(
                    200,
                    json={
                        "status": "success",
                        "checked_at": "2026-12-26T00:00:00+00:00",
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
                        ],
                        "not_found": [999],
                    },
                )
            if request.url.path == "/api/v1/internal/catalog/facets/":
                return httpx.Response(
                    200,
                    json={
                        "status": "success",
                        "facet": "both",
                        "categories": ["Accessories"],
                        "brands": ["Logitech"],
                    },
                )
            return httpx.Response(404, json={"detail": "unexpected route"})

        service = DjangoAPIService(base_url=TEST_DJANGO_BACKEND_URL, internal_secret=TEST_INTERNAL_SECRET)
        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(
            base_url=TEST_DJANGO_BACKEND_URL,
            headers=service._headers,
            transport=transport,
        ) as client:
            service._client = client

            identity = await service.validate_user_token("tok_staff_123")
            assert set(identity.keys()) == {"valid", "user_id", "username", "is_staff", "is_superuser", "error"}
            assert identity["valid"] is True
            assert identity["is_staff"] is True
            assert identity["user_id"] == 7

            vector_res = await service.vector_search(
                query_vector=deterministic_vector(EMBEDDING_DIM),
                query_text="mouse",
                top_k=3,
                min_price=10.0,
                max_price=100.0,
                category="Accessories",
                brand="Logitech",
                in_stock_only=True,
            )
            assert vector_res["engine"] == "pgvector"
            assert vector_res["count"] == 1
            assert REQUIRED_FIXTURE_KEYS <= set(vector_res["items"][0].keys())

            verify_res = await service.verify_items(item_ids=[3, 999], slugs=["logitech-mx-master-3s-wireless-mouse"])
            assert verify_res["not_found"] == [999]
            assert REQUIRED_FIXTURE_KEYS <= set(verify_res["items"][0].keys())

            facets_res = await service.get_catalog_facets(facet="both")
            assert set(facets_res.keys()) == {"status", "facet", "categories", "brands"}

        assert all(call["secret"] == TEST_INTERNAL_SECRET for call in captured)
        assert captured[0]["path"] == "/api/v1/internal/auth/validate-token/"
        assert captured[0]["json"] == {"token": "tok_staff_123"}

        assert captured[1]["path"] == "/api/v1/internal/catalog/vector-search/"
        assert set(captured[1]["json"].keys()) == {
            "query_vector",
            "query_text",
            "top_k",
            "in_stock_only",
            "min_price",
            "max_price",
            "category",
            "brand",
        }
        assert len(captured[1]["json"]["query_vector"]) == EMBEDDING_DIM

        assert captured[2]["path"] == "/api/v1/internal/catalog/items/verify/"
        assert captured[2]["json"] == {
            "item_ids": [3, 999],
            "slugs": ["logitech-mx-master-3s-wireless-mouse"],
        }

        assert captured[3]["path"] == "/api/v1/internal/catalog/facets/"
        assert captured[3]["params"] == {"facet": "both"}

    @pytest.mark.asyncio
    async def test_django_outbound_analytics_wire_contracts(self) -> None:
        """Locks wire contracts for all 7 Analytics endpoints under ENABLE_MOCK_FALLBACK=False."""
        captured: list[dict[str, Any]] = []
        staff_token = "tok_staff_analytics_999"

        def handler(request: httpx.Request) -> httpx.Response:
            raw_body = request.content.decode("utf-8") if request.content else ""
            captured.append(
                {
                    "method": request.method,
                    "path": request.url.path,
                    "params": dict(request.url.params),
                    "secret": request.headers.get("X-Internal-Secret"),
                    "authorization": request.headers.get("Authorization"),
                    "json": json.loads(raw_body) if raw_body else None,
                }
            )
            routes: dict[str, dict[str, Any]] = {
                "/api/v1/internal/analytics/query/": {
                    "status": "success",
                    "dimension": "category",
                    "total_revenue_usd": 128450.0,
                    "breakdown": [{"label": "Audio", "revenue_usd": 36950.0}],
                },
                "/api/v1/internal/inventory/health/": {
                    "status": "success",
                    "status_filter": "critical",
                    "items": [{"id": 14, "title": "Critical SKU", "stock": 2}],
                },
                "/api/v1/internal/analytics/margins/": {
                    "status": "success",
                    "group_by": "category",
                    "overall_gross_margin_pct": 41.2,
                    "items": [{"name": "Gaming", "gross_margin_pct": 28.5}],
                },
                "/api/v1/internal/analytics/funnel/": {
                    "status": "success",
                    "timeframe": "30d",
                    "conversion_rate_pct": 3.4,
                    "cart_abandonment_rate_pct": 64.5,
                },
                "/api/v1/internal/catalog/reviews-summary/": {
                    "status": "success",
                    "product_id": "42",
                    "average_rating": 4.6,
                    "total_reviews": 128,
                },
                "/api/v1/internal/customers/insights/": {
                    "status": "success",
                    "segment": "vip",
                    "segments": {"vip": 48},
                },
                "/api/v1/internal/query/raw-read/": {
                    "status": "success",
                    "sandbox_mode": "read_only",
                    "columns": ["category", "item_count"],
                    "data": [["Audio", 3], ["Gaming", 3]],
                    "rows_returned": 2,
                },
            }
            payload = routes.get(request.url.path)
            if payload is None:
                return httpx.Response(404, json={"detail": "unexpected route"})
            return httpx.Response(200, json=payload)

        service = DjangoAPIService(base_url=TEST_DJANGO_BACKEND_URL, internal_secret=TEST_INTERNAL_SECRET)
        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(
            base_url=TEST_DJANGO_BACKEND_URL,
            headers=service._headers,
            transport=transport,
        ) as client:
            service._client = client

            sales = await service.query_sales_analytics(
                date_from="2026-11-01",
                date_to="2026-11-30",
                dimension="category",
                user_token=staff_token,
            )
            inventory = await service.get_inventory_health(
                status_filter="critical",
                limit=15,
                user_token=staff_token,
            )
            margins = await service.get_product_profitability(
                group_by="category",
                limit=8,
                date_from="2026-11-01",
                date_to="2026-11-30",
                user_token=staff_token,
            )
            funnel = await service.get_funnel_and_cart_metrics(timeframe="30d", user_token=staff_token)
            reviews = await service.get_customer_reviews_summary(
                product_id="42",
                sentiment="critical",
                user_token=staff_token,
            )
            customers = await service.get_customer_segmentation(segment="vip", user_token=staff_token)
            sql_res = await service.execute_raw_sql_sandbox(
                sql_query="SELECT category, COUNT(*) AS item_count FROM catalog_item GROUP BY category",
                max_rows=100,
                user_token=staff_token,
            )

        assert all(res["status"] == "success" for res in (sales, inventory, margins, funnel, reviews, customers, sql_res))
        assert len(captured) == 7
        assert all(call["secret"] == TEST_INTERNAL_SECRET for call in captured)
        assert all(call["authorization"] == f"Bearer {staff_token}" for call in captured)

        assert captured[0]["method"] == "GET"
        assert captured[0]["path"] == "/api/v1/internal/analytics/query/"
        assert captured[0]["params"] == {
            "dimension": "category",
            "date_from": "2026-11-01",
            "date_to": "2026-11-30",
        }

        assert captured[1]["method"] == "GET"
        assert captured[1]["path"] == "/api/v1/internal/inventory/health/"
        assert captured[1]["params"] == {"status_filter": "critical", "limit": "15"}

        assert captured[2]["method"] == "GET"
        assert captured[2]["path"] == "/api/v1/internal/analytics/margins/"
        assert captured[2]["params"] == {
            "group_by": "category",
            "limit": "8",
            "date_from": "2026-11-01",
            "date_to": "2026-11-30",
        }

        assert captured[3]["method"] == "GET"
        assert captured[3]["path"] == "/api/v1/internal/analytics/funnel/"
        assert captured[3]["params"] == {"timeframe": "30d"}

        assert captured[4]["method"] == "GET"
        assert captured[4]["path"] == "/api/v1/internal/catalog/reviews-summary/"
        assert captured[4]["params"] == {"sentiment": "critical", "product_id": "42"}

        assert captured[5]["method"] == "GET"
        assert captured[5]["path"] == "/api/v1/internal/customers/insights/"
        assert captured[5]["params"] == {"segment": "vip"}

        assert captured[6]["method"] == "POST"
        assert captured[6]["path"] == "/api/v1/internal/query/raw-read/"
        assert captured[6]["json"] == {
            "sql_query": "SELECT category, COUNT(*) AS item_count FROM catalog_item GROUP BY category",
            "max_rows": 50,
        }

    @pytest.mark.asyncio
    async def test_django_analytics_non_200_returns_structured_error_without_fallback(self) -> None:
        """Non-200 Django responses on Analytics routes must surface status='error', never fallback."""
        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/api/v1/internal/analytics/margins/":
                return httpx.Response(403, json={"detail": "Staff permission required"})
            if request.url.path == "/api/v1/internal/query/raw-read/":
                return httpx.Response(500, json={"detail": "SQL execution failed"})
            return httpx.Response(404, json={"detail": "unexpected"})

        service = DjangoAPIService(base_url=TEST_DJANGO_BACKEND_URL, internal_secret=TEST_INTERNAL_SECRET)
        async with httpx.AsyncClient(
            base_url=TEST_DJANGO_BACKEND_URL,
            headers=service._headers,
            transport=httpx.MockTransport(handler),
        ) as client:
            service._client = client
            margins_err = await service.get_product_profitability(group_by="category", user_token="tok")
            sql_err = await service.execute_raw_sql_sandbox(sql_query="SELECT 1", user_token="tok")

        assert margins_err["status"] == "error"
        assert "HTTP 403" in margins_err["error"]
        assert sql_err["status"] == "error"
        assert "HTTP 500" in sql_err["error"]

    def test_catalog_fixture_seven_required_keys(self) -> None:
        raw = json.loads(CATALOG_FIXTURE_PATH.read_text(encoding="utf-8"))
        items = raw["items"]
        assert isinstance(items, list) and len(items) > 0
        for item in items:
            missing = REQUIRED_FIXTURE_KEYS - set(item.keys())
            assert not missing, f"Item {item.get('id')} missing keys: {sorted(missing)}"
            assert "name" not in item, f"Deprecated key 'name' found in item {item.get('id')}"
