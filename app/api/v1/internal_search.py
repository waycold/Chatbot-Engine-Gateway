"""Internal RAG search observability router (Fase 2 remediation).

Exposes the in-process degradation counters recorded by
`app.services.catalog_search.get_search_outcome_stats` so a real vector-engine outage
becomes a queryable signal instead of living only in `logger.warning()` calls. Follows
the same authentication and structural conventions as `app.api.v1.internal_embeddings`:
every route here is service-to-service only, gated by the shared internal secret, and
must never be reachable from a browser.
"""
import logging
from typing import Any

from fastapi import APIRouter, Depends, status

from app.core.security import verify_internal_api_secret
from app.services.catalog_search import get_search_outcome_stats

logger = logging.getLogger("ai_gateway.api.internal_search")

router = APIRouter(prefix="/internal/search", tags=["Internal — Search Observability"])


@router.get(
    "/stats",
    status_code=status.HTTP_200_OK,
    summary="RAG Degradation Counters",
    description=(
        "Cheap operational visibility into `semantic_catalog_search_with_fallback` "
        "outcomes since this process started: how often the pgvector engine served the "
        "request directly, how often it degraded to the lexical keyword engine, and how "
        "often both engines failed. These are in-process counters (reset on restart), not "
        "a durable metric store -- sufficient for a single-instance deployment."
    ),
)
async def search_stats(
    _authorized: bool = Depends(verify_internal_api_secret),
) -> dict[str, Any]:
    """Reports the current RAG degradation counters.

    Args:
        _authorized: Result of the internal secret verification dependency.

    Returns:
        A dict with `status` and the counter snapshot (`vector_success`,
        `lexical_degraded`, `error`, `total`).
    """
    stats = get_search_outcome_stats()
    return {
        "status": "ok",
        **stats,
    }
