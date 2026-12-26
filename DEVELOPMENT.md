# DEVELOPMENT.md — Chatbot-Engine-Gateway

> **Context-isolation rule:** Read sibling-project status **ONLY** from this file for orientation; never scan or edit sibling repository folders unless explicitly instructed by the user.
>
> **Evidence rule:** Do not mark an item resolved without passing command/test evidence.

## Completed Baseline (`fix/agent-isolation-and-routing` — 667 baseline tests + contract suite)

- **Abuse & IDOR protection:** `slowapi` session + IP rate limiting on public chat routes and `chat_session_owner` `HttpOnly` cookie checks on `GET/DELETE /api/v1/chat/history/{session_id}` (returns `404`, never `403`).
- **Fail-closed auth & isolation:** 3-layer tool authorization (`401`/`403` via `AgentAuthorizationError`, strict `is True` staff predicate, server-side allowlist) and per-agent session memory isolation.
- **Health & observability:** `/health/details` enforces strict `AND` of Redis + Django + `GEMINI_API_KEY` (keeping `/health` superficial for Render), embeddings outbox drains are observable, and `GET /api/v1/internal/search/stats` exposes RAG degradation counters.
- **Resilience & single-source mocks:** Unified catalog mocks under `data/catalog_fixture.json` (7 required keys), production fail-fast settings validation, pooled `httpx.AsyncClient`, and bounded `TTLCache` fallback memory.
- **Stage-A quality infrastructure:** Added `requirements-dev.txt`, `pyproject.toml` (`ruff` + `mypy`), `.agents/hooks.json` + `post_edit_check.py`, `.agents/rules/*.md`, `.agents/skills/verify-feature/SKILL.md`, `docs/FEATURE_MAP.md`, and `tests/test_cross_repo_contracts.py`.

## Live State

- **`[In Progress]` Uncommitted ES -> EN Localization Sweep (33 modified files + `tests/test_calibrate_token_ratio.py`)**
  - Standardizing agent prompts, tool-fence markers, `data/catalog_fixture.json`, widget strings, and tests to English. Must remain untouched until reviewed, tested, and committed on its own branch step.

## Prioritized Stage-B Backlog

1. **`[High]` `frontend/chat-widget.js` SSE `event:` parser leak** — Verify and fix named SSE event handling so `event: tool_start` / `event: tool_end` / `event: error` frames cannot leak into rendered assistant text or stall completion.
2. **`[High]` `generate_content_stream` missing `asyncio.timeout`** — Wrap LLM streaming calls in `app/services/llm_client.py` with explicit timeout handling raising `LLMTimeoutError` (SSE `status_code: 504`).
3. **`[High]` Constant-time secret check in `app/core/security.py`** — Replace `!=` comparison in `verify_internal_api_secret` with `hmac.compare_digest`.
4. **`[Medium]` Baseline `mypy` & `ruff` cleanup** — Fix `app/api/v1/internal_embeddings.py:70` (`int(task.get("item_id"))`), plus pre-existing `app/services/django_api.py` (3 errors) and `app/agents/` `process_stream` override annotations (5 errors), and gradual `ruff` rule burn-down (255 baseline findings).
5. **`[Medium]` Windows latency on `scripts/verify_rag_offline.py`** — `http://127.0.0.1:9` causes ~2s TCP SYN timeouts per call (~60s+ total on Windows vs instant `ECONNREFUSED` on Linux CI); switch to fast-fail transport/short timeout.
6. **`[Medium]` Missing PR/Push CI workflow** — Only `.github/workflows/keep_alive.yml` exists; add `.github/workflows/ci.yml` running `pytest -q`, `ruff check`, and `mypy app/schemas app/core app/api`.
7. **`[Blocked on Django]` Best-Seller Product Ranking (`TODO(hallazgo-D)`)** — Do not add `dimension="product"` or `sort_by` in `app/agents/tools.py` without coordinated `ecommerce_Django` deployment.
8. **`[Low]` Cross-repo `chat-widget.js` sync** — Propagate finalized widget fixes downstream to `ecommerce_Django/static/js/chat-widget.js` and `Portfolio/public/chat-widget.js`.

## Shared Contracts Summary

Full wire specification lives in [`docs/FEATURE_MAP.md`](./docs/FEATURE_MAP.md):
- **Public / Widget (`ecommerce_Django` & `Portfolio`):** `POST /api/v1/chat`, `POST /api/v1/chat/stream` (exact SSE frame sequence + `event: error`), `GET /api/v1/chat/agents`, `GET/DELETE /api/v1/chat/history/{session_id}` (`404` on unowned), `GET /health`, `GET /health/details`, `GET /ping`.
- **Inbound Internal (`X-Internal-Secret`):** `POST /api/v1/internal/embeddings/{wake,process-pending}`, `GET /api/v1/internal/embeddings/status`, `GET /api/v1/internal/search/stats`.
- **Outbound Django (`X-Internal-Secret`):** `validate-token`, `vector-search`, `items/verify`, `facets`, `embeddings/{pending,upsert,mark-error}`, and `data/catalog_fixture.json` (7 required keys).

## Ecosystem Snapshot (Sibling Projects — Read-Only Orientation)

- **`ecommerce_Django`:** Django 5.2 LTS + Neon Postgres/`pgvector`; 19 `/api/v1/internal/` endpoints live (364 tests). Migrating `Scenario Lab` and `AI Copilot` views to Vanilla charcoal design system; `Order.shipping_cost` migration `0003`.
- **`Portfolio`:** React 19 + Vite 8 + Tailwind v4 SPA on GitHub Pages embedding the `portfolio`-locked Shadow DOM widget. Mixed ES/EN copy and stale stats in `src/data/projects/{chatbot,ecommerce}.js`, 9 `oxlint` warnings, no automated UI tests.
