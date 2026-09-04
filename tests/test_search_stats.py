"""Tests for the RAG degradation counter and its internal observability endpoint (Fase 2
remediation).

Before this change, a pgvector outage was only ever visible as a `logger.warning()` line
— no counter, no gauge, no queryable endpoint existed anywhere. These tests pin down two
things: `semantic_catalog_search_with_fallback` actually increments the right bucket for
each outcome (vector success / lexical degradation / total failure), and that count is
readable from `GET /api/v1/internal/search/stats`, gated by the same internal secret as
the embeddings router.
"""
from typing import Any, Generator

import pytest
from fastapi import status
from fastapi.testclient import TestClient

from app.core.config import settings
from app.services import catalog_search
from app.services.catalog_search import (
    get_search_outcome_stats,
    semantic_catalog_search_with_fallback,
)
from tests.conftest import FailingEmbeddingService, StubEmbeddingService
from tests.test_catalog_search import (
    HealthyDjangoService,
    TotallyDownDjangoService,
)

STATS_URL = f"{settings.API_V1_STR}/internal/search/stats"


@pytest.fixture(autouse=True)
def _reset_search_outcome_counters() -> Generator[None, None, None]:
    """Isolates every test in this module from counts left over by any other test.

    The counter is deliberately real module-level state (not a fixture-injected double),
    since that is exactly what production increments — so isolation here comes from
    swapping in a fresh dict around each test, not from reaching into the production
    counting logic.
    """
    original = catalog_search._SEARCH_OUTCOME_COUNTS
    catalog_search._SEARCH_OUTCOME_COUNTS = {"vector_success": 0, "lexical_degraded": 0, "error": 0}
    yield
    catalog_search._SEARCH_OUTCOME_COUNTS = original


# ==============================================================================
# Counter increments (calling the degradation layer directly)
# ==============================================================================

class TestSearchOutcomeCounter:
    """Verifies `semantic_catalog_search_with_fallback` records the right outcome bucket."""

    @pytest.mark.asyncio
    async def test_vector_success_increments_vector_success_bucket(
        self, mock_embedding_service: StubEmbeddingService
    ) -> None:
        """A clean pgvector hit must count as `vector_success`, not go unrecorded."""
        django = HealthyDjangoService()

        result = await semantic_catalog_search_with_fallback(
            query="curso de fastapi",
            embedding_service=mock_embedding_service,
            django_service=django,
        )

        assert result["status"] == "success"
        stats = get_search_outcome_stats()
        assert stats["vector_success"] == 1
        assert stats["lexical_degraded"] == 0
        assert stats["error"] == 0
        assert stats["total"] == 1

    @pytest.mark.asyncio
    async def test_vector_failure_increments_lexical_degraded_bucket(
        self, mock_embedding_service: StubEmbeddingService, failing_django_service: Any
    ) -> None:
        """pgvector down but keyword search still serving must count as `lexical_degraded`."""
        result = await semantic_catalog_search_with_fallback(
            query="curso de fastapi",
            embedding_service=mock_embedding_service,
            django_service=failing_django_service,
        )

        assert result["status"] == "degraded"
        stats = get_search_outcome_stats()
        assert stats["vector_success"] == 0
        assert stats["lexical_degraded"] == 1
        assert stats["error"] == 0

    @pytest.mark.asyncio
    async def test_both_engines_down_increments_error_bucket(
        self, mock_embedding_service: StubEmbeddingService
    ) -> None:
        """A total outage (both engines down) must count as `error`, not be dropped."""
        django = TotallyDownDjangoService()

        result = await semantic_catalog_search_with_fallback(
            query="curso de fastapi",
            embedding_service=mock_embedding_service,
            django_service=django,
        )

        assert result["status"] == "error"
        stats = get_search_outcome_stats()
        assert stats["vector_success"] == 0
        assert stats["lexical_degraded"] == 0
        assert stats["error"] == 1

    @pytest.mark.asyncio
    async def test_embedding_failure_increments_lexical_degraded_bucket(
        self, failing_embedding_service: FailingEmbeddingService, failing_django_service: Any
    ) -> None:
        """An embedding-generation failure degrades to lexical search too, same bucket.

        Uses `failing_django_service` (lexical engine healthy) rather than
        `HealthyDjangoService` here: the embedding failure happens before `vector_search`
        would ever be called, so a Django double whose lexical path is expected to serve
        the request is the correct double, not one that asserts lexical must stay idle.
        """
        result = await semantic_catalog_search_with_fallback(
            query="curso de fastapi",
            embedding_service=failing_embedding_service,
            django_service=failing_django_service,
        )

        assert result["status"] == "degraded"
        stats = get_search_outcome_stats()
        assert stats["lexical_degraded"] == 1

    @pytest.mark.asyncio
    async def test_repeated_degradations_accumulate_across_calls(
        self, mock_embedding_service: StubEmbeddingService, failing_django_service: Any
    ) -> None:
        """N separate degraded calls must leave the counter reading exactly N, not 1 or N+baseline."""
        for _ in range(5):
            result = await semantic_catalog_search_with_fallback(
                query="curso de fastapi",
                embedding_service=mock_embedding_service,
                django_service=failing_django_service,
            )
            assert result["status"] == "degraded"

        stats = get_search_outcome_stats()
        assert stats["lexical_degraded"] == 5
        assert stats["total"] == 5

    @pytest.mark.asyncio
    async def test_mixed_outcomes_are_tallied_independently(
        self, mock_embedding_service: StubEmbeddingService, failing_django_service: Any
    ) -> None:
        """Different outcomes across calls must land in their own buckets, not clobber each other."""
        healthy = HealthyDjangoService()
        down = TotallyDownDjangoService()

        await semantic_catalog_search_with_fallback(
            query="a", embedding_service=mock_embedding_service, django_service=healthy
        )
        await semantic_catalog_search_with_fallback(
            query="b", embedding_service=mock_embedding_service, django_service=healthy
        )
        await semantic_catalog_search_with_fallback(
            query="c", embedding_service=mock_embedding_service, django_service=failing_django_service
        )
        await semantic_catalog_search_with_fallback(
            query="d", embedding_service=mock_embedding_service, django_service=down
        )

        stats = get_search_outcome_stats()
        assert stats["vector_success"] == 2
        assert stats["lexical_degraded"] == 1
        assert stats["error"] == 1
        assert stats["total"] == 4


# ==============================================================================
# GET /api/v1/internal/search/stats
# ==============================================================================

class TestSearchStatsEndpoint:
    """Verifies the internal endpoint reflects the counter and reuses the shared auth."""

    def test_requires_internal_secret(self, sync_client: TestClient) -> None:
        """No `X-Internal-Secret` header at all must be rejected, mirroring the embeddings router."""
        response = sync_client.get(STATS_URL)
        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    def test_rejects_wrong_internal_secret(
        self, sync_client: TestClient, invalid_internal_headers: dict[str, str]
    ) -> None:
        """A wrong secret must be rejected exactly like every other internal route."""
        response = sync_client.get(STATS_URL, headers=invalid_internal_headers)
        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    def test_reports_zero_counts_before_any_search(
        self, sync_client: TestClient, valid_internal_headers: dict[str, str]
    ) -> None:
        """A freshly reset counter must read as all-zero, not missing keys or None."""
        response = sync_client.get(STATS_URL, headers=valid_internal_headers)
        assert response.status_code == status.HTTP_200_OK
        data = response.json()
        assert data["status"] == "ok"
        assert data["vector_success"] == 0
        assert data["lexical_degraded"] == 0
        assert data["error"] == 0
        assert data["total"] == 0

    @pytest.mark.asyncio
    async def test_endpoint_reflects_forced_degradations(
        self,
        sync_client: TestClient,
        valid_internal_headers: dict[str, str],
        mock_embedding_service: StubEmbeddingService,
        failing_django_service: Any,
    ) -> None:
        """Forcing N real degradations through the fallback layer must show up as N over HTTP.

        This is the end-to-end assertion: a caller that only has HTTP access to the
        service (exactly the position a monitoring script or a human operator is in)
        must be able to see that pgvector has been degrading, without reading logs.
        """
        degradation_count = 4
        for _ in range(degradation_count):
            result = await semantic_catalog_search_with_fallback(
                query="curso de fastapi",
                embedding_service=mock_embedding_service,
                django_service=failing_django_service,
            )
            assert result["status"] == "degraded"

        response = sync_client.get(STATS_URL, headers=valid_internal_headers)
        assert response.status_code == status.HTTP_200_OK
        data = response.json()
        assert data["lexical_degraded"] == degradation_count
        assert data["vector_success"] == 0
        assert data["total"] == degradation_count
