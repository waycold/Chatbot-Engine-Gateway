"""Tests for external-only KnowledgeBaseService (store policies + portfolio context).

Covers:
- Fetching e-commerce store policies from Django `GET /api/v1/internal/store/policies/`
  with TTL + ETag (`If-None-Match` -> `304 Not Modified`) caching.
- Fetching portfolio context from `PORTFOLIO_CONTEXT_URL` via an independent
  `httpx.AsyncClient` (zero Django coupling) with TTL + ETag caching.
- Zero hardcoded fallback invariant: unreachable/erroring/unconfigured sources always
  return `None` so agents apologize cleanly instead of serving stale data.
"""
from __future__ import annotations

import httpx
import pytest
from app.agents.ecommerce import EcommerceAgent
from app.agents.portfolio import PORTFOLIO_UNAVAILABLE_CONTEXT, PortfolioAgent
from app.schemas.payload import ChatRequest
from app.services.django_api import DjangoAPIService
from app.services.knowledge_base import KnowledgeBaseService


def _make_django_service(handler) -> DjangoAPIService:
    """Builds a DjangoAPIService backed by an in-memory httpx.MockTransport."""
    service = DjangoAPIService(
        base_url="http://test-django:8000",
        internal_secret="test-internal-secret-67890",
    )
    service._client = httpx.AsyncClient(
        base_url="http://test-django:8000",
        headers=service._headers,
        transport=httpx.MockTransport(handler),
    )
    return service


class TestExternalStorePolicies:
    """Verifies Django `GET /api/v1/internal/store/policies/` fetch, TTL, ETag, and no-fallback."""

    @pytest.mark.asyncio
    async def test_fetches_policies_caches_by_ttl_and_revalidates_with_etag_304(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        now = 1000.0
        monkeypatch.setattr("app.services.knowledge_base.time.time", lambda: now)

        calls: list[dict[str, str | None]] = []

        def _handler(request: httpx.Request) -> httpx.Response:
            assert request.url.path == "/api/v1/internal/store/policies/"
            assert request.headers.get("X-Internal-Secret") == "test-internal-secret-67890"
            if_none_match = request.headers.get("If-None-Match")
            calls.append({"if_none_match": if_none_match})
            if if_none_match == '"etag-v1"':
                return httpx.Response(304)
            return httpx.Response(
                200,
                json={"content": "# Policies v1\nAll sales are final.", "etag": '"etag-v1"'},
                headers={"ETag": '"etag-v1"'},
            )

        django = _make_django_service(_handler)
        kb = KnowledgeBaseService(django_service=django, ecommerce_ttl_seconds=60.0)

        # 1. Cold fetch
        assert await kb.get_ecommerce_context() == "# Policies v1\nAll sales are final."
        assert len(calls) == 1
        assert calls[0]["if_none_match"] is None

        # 2. Within TTL -> zero network calls
        now += 30.0
        assert await kb.get_ecommerce_context() == "# Policies v1\nAll sales are final."
        assert len(calls) == 1

        # 3. After TTL -> sends If-None-Match, gets 304, refreshes cache
        now += 40.0
        assert await kb.get_ecommerce_context() == "# Policies v1\nAll sales are final."
        assert len(calls) == 2
        assert calls[1]["if_none_match"] == '"etag-v1"'

        await django.close()

    @pytest.mark.asyncio
    async def test_returns_none_without_hardcoded_fallback_on_django_error(self) -> None:
        def _handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(503, text="Service Unavailable")

        django = _make_django_service(_handler)
        kb = KnowledgeBaseService(django_service=django)

        assert await kb.get_ecommerce_context() is None
        await django.close()

    @pytest.mark.asyncio
    async def test_returns_none_on_empty_json_content(self) -> None:
        def _handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"content": "   "})

        django = _make_django_service(_handler)
        kb = KnowledgeBaseService(django_service=django)

        assert await kb.get_ecommerce_context() is None
        await django.close()

    @pytest.mark.asyncio
    async def test_returns_none_on_network_failure(self) -> None:
        def _handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("connection refused")

        django = _make_django_service(_handler)
        kb = KnowledgeBaseService(django_service=django)

        assert await kb.get_ecommerce_context() is None
        await django.close()


class TestExternalPortfolioContext:
    """Verifies external `PORTFOLIO_CONTEXT_URL` fetch, TTL, ETag, and strict Django independence."""

    @pytest.mark.asyncio
    async def test_fetches_portfolio_markdown_with_ttl_and_etag_304(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        now = 2000.0
        monkeypatch.setattr("app.services.knowledge_base.time.time", lambda: now)

        calls: list[dict[str, str | None]] = []

        def _handler(request: httpx.Request) -> httpx.Response:
            # Must NEVER send Django's internal secret to the public portfolio host.
            assert "X-Internal-Secret" not in request.headers
            if_none_match = request.headers.get("If-None-Match")
            calls.append({"if_none_match": if_none_match})
            if if_none_match == '"port-v1"':
                return httpx.Response(304)
            return httpx.Response(
                200,
                text="# Facundo\nSenior Fullstack & AI Engineer",
                headers={"Content-Type": "text/markdown; charset=utf-8", "ETag": '"port-v1"'},
            )

        async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as client:
            kb = KnowledgeBaseService(
                portfolio_url="https://waycold.github.io/portfolio-context.md",
                http_client=client,
                portfolio_ttl_seconds=120.0,
            )

            assert await kb.get_portfolio_context() == "# Facundo\nSenior Fullstack & AI Engineer"
            assert len(calls) == 1

            now += 60.0
            assert await kb.get_portfolio_context() == "# Facundo\nSenior Fullstack & AI Engineer"
            assert len(calls) == 1

            now += 70.0
            assert await kb.get_portfolio_context() == "# Facundo\nSenior Fullstack & AI Engineer"
            assert len(calls) == 2
            assert calls[1]["if_none_match"] == '"port-v1"'

    @pytest.mark.asyncio
    async def test_returns_none_when_portfolio_url_is_unconfigured(self) -> None:
        kb = KnowledgeBaseService(portfolio_url="")
        assert await kb.get_portfolio_context() is None

    @pytest.mark.asyncio
    async def test_returns_none_on_empty_json_content(self) -> None:
        def _handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"content": ""})

        async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as client:
            kb = KnowledgeBaseService(
                portfolio_url="https://waycold.github.io/portfolio-context.md",
                http_client=client,
            )
            assert await kb.get_portfolio_context() is None

    @pytest.mark.asyncio
    async def test_returns_none_when_portfolio_host_fails(self) -> None:
        def _handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("portfolio host unreachable")

        async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as client:
            kb = KnowledgeBaseService(
                portfolio_url="https://waycold.github.io/portfolio-context.md",
                http_client=client,
            )
            assert await kb.get_portfolio_context() is None


class TestAgentUnavailabilityGuidance:
    """Verifies agents instruct clean apology (never fabricated facts) when external data fails."""

    @pytest.mark.asyncio
    async def test_portfolio_agent_injects_unavailable_notice_when_external_source_fails(self) -> None:
        kb = KnowledgeBaseService(portfolio_url="")
        agent = PortfolioAgent(knowledge_service=kb)
        req = ChatRequest(agent_id="portfolio", session_id="s_port_unavail", message="Tell me about yourself")

        context = await agent.get_context_augmentation(req)
        assert context == PORTFOLIO_UNAVAILABLE_CONTEXT
        assert "unavailable" in context.lower()

    @pytest.mark.asyncio
    async def test_ecommerce_agent_injects_policies_unavailable_notice_when_django_fails(self) -> None:
        def _handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(503, text="down")

        django = _make_django_service(_handler)
        kb = KnowledgeBaseService(django_service=django)
        agent = EcommerceAgent(knowledge_service=kb)
        agent.django_service = django
        req = ChatRequest(agent_id="ecommerce", session_id="s_ecom_unavail", message="What are your shipping rates?")

        context = await agent.get_context_augmentation(req)
        assert context is not None
        assert "[Business Policies Status]: unavailable" in context
        await django.close()
