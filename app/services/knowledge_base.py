"""External Knowledge Base service for fetching and caching remote static context.

Fetches near-static text from external domain owners using TTL + ETag (`If-None-Match`)
caching so chat turns never pay a network round trip on every message while keeping each
project as the single source of truth for its own domain:

- **Store policies (`EcommerceAgent`)**: fetched from Django
  `GET /api/v1/internal/store/policies/` via `DjangoAPIService` (authenticated with
  `X-Internal-Secret`).
- **Portfolio context (`PortfolioAgent`)**: fetched from the public HTTPS URL configured
  in `settings.PORTFOLIO_CONTEXT_URL` using an independent `httpx.AsyncClient` (zero
  coupling to Django).

Zero hardcoded fallbacks: if an upstream source is unconfigured, unreachable, or returns
an error, both methods return `None` so the calling agent can apologize cleanly instead
of serving stale or fabricated data.
"""
from __future__ import annotations

import json
import logging
import time
from typing import Any

import httpx

from app.core.config import settings
from app.services.django_api import DjangoAPIService, get_django_api_service

logger = logging.getLogger("ai_gateway.knowledge_base")


class KnowledgeBaseService:
    """Asynchronous service for fetching and caching external Markdown/JSON context.

    Uses per-source TTL caching with HTTP ETag (`If-None-Match` -> `304 Not Modified`)
    revalidation. Never falls back to hardcoded text when upstream sources fail.
    """

    def __init__(
        self,
        *,
        portfolio_url: str | None = None,
        django_service: DjangoAPIService | None = None,
        http_client: httpx.AsyncClient | None = None,
        ecommerce_ttl_seconds: float | None = None,
        portfolio_ttl_seconds: float | None = None,
        timeout_seconds: float | None = None,
    ) -> None:
        self._portfolio_url_override = portfolio_url
        self._django_service = django_service
        self._external_http_client = http_client
        self._owned_http_client: httpx.AsyncClient | None = None
        self._ecommerce_ttl_override = ecommerce_ttl_seconds
        self._portfolio_ttl_override = portfolio_ttl_seconds
        self._timeout_override = timeout_seconds
        # Cache structure: {cache_key: {"content": str, "etag": Optional[str], "fetched_at": float}}
        self._cache: dict[str, dict[str, Any]] = {}

    @property
    def portfolio_url(self) -> str:
        """Returns the configured external URL for portfolio context."""
        raw = (
            self._portfolio_url_override
            if self._portfolio_url_override is not None
            else settings.PORTFOLIO_CONTEXT_URL
        )
        return str(raw or "").strip()

    @property
    def ecommerce_ttl_seconds(self) -> float:
        """Returns the cache TTL in seconds for store policies."""
        if self._ecommerce_ttl_override is not None:
            return float(self._ecommerce_ttl_override)
        return float(settings.ECOMMERCE_POLICIES_CACHE_TTL_SECONDS)

    @property
    def portfolio_ttl_seconds(self) -> float:
        """Returns the cache TTL in seconds for portfolio context."""
        if self._portfolio_ttl_override is not None:
            return float(self._portfolio_ttl_override)
        return float(settings.PORTFOLIO_CONTEXT_CACHE_TTL_SECONDS)

    @property
    def timeout_seconds(self) -> float:
        """Returns the HTTP timeout in seconds for external context fetches."""
        if self._timeout_override is not None:
            return float(self._timeout_override)
        return float(settings.CONTEXT_FETCH_TIMEOUT_SECONDS)

    def _get_django_service(self) -> DjangoAPIService:
        """Returns the injected or singleton DjangoAPIService."""
        return self._django_service or get_django_api_service()

    def _get_http_client(self) -> httpx.AsyncClient:
        """Returns the injected or lazily created standalone httpx.AsyncClient."""
        if self._external_http_client is not None:
            return self._external_http_client
        if self._owned_http_client is None or self._owned_http_client.is_closed:
            self._owned_http_client = httpx.AsyncClient(
                timeout=self.timeout_seconds,
                follow_redirects=True,
            )
        return self._owned_http_client

    async def close(self) -> None:
        """Closes the internally owned HTTP client if one was created."""
        if self._owned_http_client is not None and not self._owned_http_client.is_closed:
            await self._owned_http_client.aclose()
            self._owned_http_client = None

    @staticmethod
    def _extract_remote_content(response: httpx.Response) -> str | None:
        """Extracts plain text or JSON content from a 200 OK HTTP response."""
        content_type = (response.headers.get("content-type") or "").lower()
        text = response.text.strip()
        if not text:
            return None

        if "application/json" in content_type or text.startswith("{"):
            try:
                parsed = response.json()
                if isinstance(parsed, dict):
                    if "content" in parsed:
                        raw_content = parsed.get("content")
                        if isinstance(raw_content, str) and raw_content.strip():
                            return raw_content.strip()
                        return None
                    return json.dumps(parsed, ensure_ascii=False, indent=2)
                return json.dumps(parsed, ensure_ascii=False, indent=2)
            except (ValueError, TypeError):
                return text

        return text

    async def get_ecommerce_context(self) -> str | None:
        """Fetches e-commerce store policies from Django with TTL + ETag caching.

        Returns:
            The policy text on success (or fresh cache hit), or `None` when Django is
            unreachable or returns an error. Never returns hardcoded fallback text.
        """
        cache_key = "ecommerce_policies"
        now = time.time()
        cached = self._cache.get(cache_key)

        if cached and (now - cached["fetched_at"]) < self.ecommerce_ttl_seconds:
            return str(cached["content"])

        cached_etag = cached.get("etag") if cached else None
        result = await self._get_django_service().get_store_policies(etag=cached_etag)

        status_val = result.get("status") if isinstance(result, dict) else None
        if status_val == "not_modified" and cached:
            cached["fetched_at"] = now
            logger.debug("Store policies unchanged (304 Not Modified); refreshed cache TTL.")
            return str(cached["content"])

        if status_val == "success":
            content = str(result.get("content") or "").strip()
            if content:
                self._cache[cache_key] = {
                    "content": content,
                    "etag": result.get("etag"),
                    "fetched_at": now,
                }
                logger.info("Fetched store policies from Django (%d bytes).", len(content))
                return content

        logger.warning(
            "Store policies unavailable from Django (%s); returning None without hardcoded fallback.",
            result.get("error") if isinstance(result, dict) else "invalid response",
        )
        return None

    async def get_portfolio_context(self) -> str | None:
        """Fetches portfolio context from `PORTFOLIO_CONTEXT_URL` with TTL + ETag caching.

        Completely independent of Django. Returns `None` if `PORTFOLIO_CONTEXT_URL` is
        not configured or the remote request fails. Never returns hardcoded fallback text.
        """
        url = self.portfolio_url
        if not url:
            logger.warning("PORTFOLIO_CONTEXT_URL is not configured; returning None.")
            return None

        cache_key = f"portfolio:{url}"
        now = time.time()
        cached = self._cache.get(cache_key)

        if cached and (now - cached["fetched_at"]) < self.portfolio_ttl_seconds:
            return str(cached["content"])

        headers: dict[str, str] = {}
        if cached and cached.get("etag"):
            headers["If-None-Match"] = str(cached["etag"])

        try:
            client = self._get_http_client()
            response = await client.get(url, headers=headers, timeout=self.timeout_seconds)

            if response.status_code == 304 and cached:
                cached["fetched_at"] = now
                logger.debug("Portfolio context unchanged (304 Not Modified); refreshed cache TTL.")
                return str(cached["content"])

            if response.status_code == 200:
                content = self._extract_remote_content(response)
                if content:
                    self._cache[cache_key] = {
                        "content": content,
                        "etag": response.headers.get("etag"),
                        "fetched_at": now,
                    }
                    logger.info("Fetched portfolio context from '%s' (%d bytes).", url, len(content))
                    return content
                logger.warning("Portfolio context at '%s' returned an empty body.", url)
                return None

            logger.warning(
                "Failed to fetch portfolio context from '%s': HTTP %s.",
                url,
                response.status_code,
            )
            return None
        except Exception as exc:
            logger.warning("Error fetching portfolio context from '%s': %s", url, exc)
            return None

    def clear_cache(self) -> None:
        """Clears all cached external context entries."""
        self._cache.clear()


# Global singleton instance
_knowledge_base_service: KnowledgeBaseService | None = None


def get_knowledge_base_service() -> KnowledgeBaseService:
    """Returns the singleton instance of KnowledgeBaseService."""
    global _knowledge_base_service
    if _knowledge_base_service is None:
        _knowledge_base_service = KnowledgeBaseService()
    return _knowledge_base_service
