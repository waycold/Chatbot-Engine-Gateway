---
trigger: glob
globs:
  - "app/services/embeddings.py"
  - "app/services/llm_client.py"
  - "app/services/catalog_search.py"
  - "app/core/config.py"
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

## Single Mock Catalog & Runtime RAG Data (`data/**`)

- `data/catalog_fixture.json` is the single mock catalog source. Every item MUST expose the 7 required keys: `id`, `title`, `slug`, `price`, `stock`, `brand`, `category` (`name` is deprecated).
- Never invent product slugs in Python code or tests; derive slugs only from `data/catalog_fixture.json`.
- Do **not** delete or truncate `data/ecommerce_business_context.md`; it is runtime RAG data loaded by `KnowledgeBaseService`.
