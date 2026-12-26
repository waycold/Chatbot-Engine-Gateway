---
trigger: glob
globs:
  - "app/services/embeddings.py"
  - "app/services/llm_client.py"
  - "app/services/catalog_search.py"
  - "app/core/config.py"
  - "tests/fixtures/catalog_fixture.json"
  - "data/**"
---

# Gateway RAG & LLM Contracts

## Embeddings Integrity (`app/services/embeddings.py`)

- MUST **never** add a mock fallback vector generator.
- MUST **never** route embedding requests through OpenRouter. Fake or mismatched vectors silently corrupt the `768`-dim `pgvector` index.
- Preserve asymmetric task types:
  - `RETRIEVAL_DOCUMENT` for catalog ingestion (`/internal/embeddings/*`).
  - `RETRIEVAL_QUERY` for live user catalog search.

## Separate Context Budgets (`app/core/config.py`)

Never conflate embedding input caps with chat prompt grounding caps:
- `EMBEDDING_INPUT_MAX_CHARS` (`6000`) — primary embedding model input cap.
- `EMBEDDING_FALLBACK_MAX_CHARS` (`4500`) — fallback embedding model input cap.
- `PROMPT_CONTEXT_MAX_CHARS` (`24000`) — grounding block injected into chat prompts.

## Single Mock Catalog & External Context (`tests/fixtures/catalog_fixture.json`, `data/**`)

- `tests/fixtures/catalog_fixture.json` (v2, 18 Amazon-style retail items, 6 categories, 8 brands, OOS items `id: 9` and `id: 12`) is the single mock catalog source (used by offline tests and tooling when `ENABLE_MOCK_FALLBACK=true` is explicitly set; `ENABLE_MOCK_FALLBACK` always defaults to `False`). Every item MUST expose the 7 required keys: `id`, `title`, `slug`, `price`, `stock`, `brand`, `category` (`name` is deprecated).
- Never invent product slugs in Python code or tests; derive slugs only from `tests/fixtures/catalog_fixture.json`.
- Store policies (`EcommerceAgent`) and portfolio context (`PortfolioAgent`) are fetched externally (`GET /api/v1/internal/store/policies/` and `PORTFOLIO_CONTEXT_URL`) with TTL + `ETag` caching and **zero hardcoded fallback text**. On upstream failure, return `None` so agents apologize cleanly. (`data/**` holds external-context notes/assets if added; no hardcoded context files.)
