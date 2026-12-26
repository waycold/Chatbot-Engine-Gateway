# DEVELOPMENT.md — Chatbot-Engine-Gateway

> **Context-isolation rule:** Read sibling-project status **ONLY** from this file for orientation. In sibling repos, you may edit **ONLY** `DEVELOPMENT.md` to keep cross-project status/contracts in sync; never scan or edit other sibling files unless explicitly instructed by the user.
>
> **Evidence rule:** Do not mark an item resolved without passing command/test evidence.

## Completed Baseline (`fix/agent-isolation-and-routing` — 690 pytest tests + 5 Node SSE tests)

- **Abuse & IDOR protection:** `slowapi` session + IP rate limiting on public chat routes and `chat_session_owner` `HttpOnly` cookie checks on `GET/DELETE /api/v1/chat/history/{session_id}` (returns `404`, never `403`).
- **Fail-closed auth & isolation:** 3-layer tool authorization (`401`/`403` via `AgentAuthorizationError`, strict `is True` staff predicate, server-side allowlist) and per-agent session memory isolation.
- **Health & observability:** `/health/details` enforces strict `AND` of Redis + Django + `GEMINI_API_KEY` (keeping `/health` superficial for Render), embeddings outbox drains are observable, and `GET /api/v1/internal/search/stats` exposes RAG degradation counters.
- **Resilience & single-source mocks:** Unified catalog mocks under `data/catalog_fixture.json` (7 required keys), production fail-fast settings validation, pooled `httpx.AsyncClient`, and bounded `TTLCache` fallback memory.
- **ES -> EN localization sweep (`d2685ae`):** Standardized agent prompts, tool-fence markers, `data/catalog_fixture.json`, widget strings, scripts, and tests to English.
- **Stage-A quality infrastructure (`c010365`):** Added `requirements-dev.txt`, `pyproject.toml` (`ruff` + `mypy`), `.agents/hooks.json` + `post_edit_check.py`, `.agents/rules/*.md`, `.agents/skills/verify-feature/SKILL.md`, `docs/FEATURE_MAP.md`, and `tests/test_cross_repo_contracts.py`.
- **`chat-widget.js` SSE parser fix (`23c6020`) & cross-repo sync:** Properly handles `event: tool_start` / `tool_end` / `error` SSE framing, CRLF/chunk splits, and `[DONE]` termination without leaking frames (`node --test tests/test_chat_widget_sse.mjs`: `5 pass, 0 fail`). Downstream sync to `ecommerce_Django` and `Portfolio` tracked/handled separately outside this repo.
- **Stage-B Gateway hardening (`92475e1`):**
  - `app/api/v1/internal_embeddings.py`: Guarded `task.get("item_id")` against `None` (raises `ValueError("Missing item_id in embedding task.")` so poison records are isolated); `.\venv\Scripts\python.exe -m mypy app/schemas app/core app/api` -> `Success: no issues found in 11 source files`.
  - `app/services/llm_client.py`: Wrapped `generate_content_stream` async acquisition + iteration in `async with asyncio.timeout(self.timeout):` with clean transient fallback (`tests/test_services.py` regression test passes).
  - `app/core/security.py`: Replaced `!=` with `hmac.compare_digest` in `verify_internal_api_secret` and sorted imports (`.\venv\Scripts\python.exe -m ruff check tests\test_cross_repo_contracts.py .agents\hooks\post_edit_check.py app\core\security.py` -> `All checks passed!`; invalid same-length secret test added in `tests/test_cross_repo_contracts.py`).
  - Full suite verification: `.\venv\Scripts\python.exe -m pytest -q` -> `690 passed in 4.53s`.
- **PR/Push CI workflow (`d262737`):** Added `.github/workflows/ci.yml` running `pytest -q`, `mypy app/schemas app/core app/api`, targeted `ruff check`, and `node --test tests/test_chat_widget_sse.mjs` on `push` (`main`, `fix/**`, `feat/**`) and `pull_request` (`main`).
- **External-only context & zero hardcoded fallbacks (2026-12-26):**
  - Deleted `data/ecommerce_business_context.md` and `data/portfolio_context.md`, removed `DEFAULT_ECOMMERCE_FALLBACK_CONTEXT`, `DEFAULT_PORTFOLIO_FALLBACK_CONTEXT`, and the deprecated `DjangoAPIService.get_portfolio_data()` stub.
  - Refactored `app/services/knowledge_base.py` to fetch external store policies via `DjangoAPIService.get_store_policies()` (`GET /api/v1/internal/store/policies/`) and external portfolio context via `PORTFOLIO_CONTEXT_URL` using an independent `httpx.AsyncClient` with TTL + `ETag` (`If-None-Match` -> `304 Not Modified`) caching and zero hardcoded fallbacks (`None` on failure).
  - Enforced `ENABLE_MOCK_FALLBACK=False` by default in every environment (`app/core/config.py`), aligned `PortfolioAgent.process_stream` with `BaseAgent`, hardened `PortfolioAgent` and `EcommerceAgent` unavailability apology prompts, and cleaned `LLMClientService._generate_fallback_response` so raw `contents` are never leaked.
  - Verified with `pytest -q` (`691 passed in 4.21s`), `mypy app/schemas app/core app/api` (`0 errors`), and `node --test tests/test_chat_widget_sse.mjs` (`5/5 pass`).

## Live State

- Branch `fix/agent-isolation-and-routing` with external-only context migration verified locally (`691 passed`, `mypy` 0 errors, Node SSE `5/5`).

## Prioritized Stage-B Backlog (Open)

1. **`[Medium]` Modularize `app/services/django_api.py` & move `catalog_fixture.json` to `tests/fixtures/`** — Split `django_api.py` into focused clients (`ecommerce_client.py`, `analytics_client.py`, `auth_client.py`) and move `data/catalog_fixture.json` to `tests/fixtures/` (updating `tests/test_cross_repo_contracts.py`, `tests/test_catalog_search.py`, and `scripts/calibrate_token_ratio.py`).
2. **`[Medium]` Windows latency on `scripts/verify_rag_offline.py`** — `http://127.0.0.1:9` causes ~2s TCP SYN timeouts per call (~60s+ total on Windows vs instant `ECONNREFUSED` on Linux CI); switch to fast-fail transport/short timeout.
3. **`[Medium]` Broader `mypy` & `ruff` baseline cleanup** — Remaining pre-existing `mypy` errors outside `app/schemas app/core app/api` (in `app/services/django_api.py`) and gradual repo-wide `ruff` burn-down.
4. **`[Blocked on Django]` Best-Seller Product Ranking (`TODO(hallazgo-D)`)** — Do not add `dimension="product"` or `sort_by` in `app/agents/tools.py` without coordinated `ecommerce_Django` deployment.

## Shared Contracts Summary

Full wire specification lives in [`docs/FEATURE_MAP.md`](./docs/FEATURE_MAP.md):
- **Public / Widget (`ecommerce_Django` & `Portfolio`):** `POST /api/v1/chat`, `POST /api/v1/chat/stream` (exact SSE frame sequence + `event: error`), `GET /api/v1/chat/agents`, `GET/DELETE /api/v1/chat/history/{session_id}` (`404` on unowned), `GET /health`, `GET /health/details`, `GET /ping`.
- **Inbound Internal (`X-Internal-Secret`):** `POST /api/v1/internal/embeddings/{wake,process-pending}`, `GET /api/v1/internal/embeddings/status`, `GET /api/v1/internal/search/stats`.
- **Outbound Django (`X-Internal-Secret`):** `validate-token`, `store/policies/`, `vector-search`, `items/verify`, `facets`, `embeddings/{pending,upsert,mark-error}`, and `data/catalog_fixture.json` (7 required keys).

## Ecosystem Snapshot (Sibling Projects — Read-Only Orientation)

- **`ecommerce_Django`:** Django 5.2 LTS + Neon Postgres/`pgvector`; **20** `/api/v1/internal/` endpoints live (including `GET store/policies/` with `ETag`/`304`, **364 tests passing**). `AI Copilot` and `Scenario Lab` migrated to Vanilla charcoal UI (`1270564`); `Order.shipping_cost` migration `0003`; `chat-widget.js` SSE fix synced (`d9a387f`). `simulator.html` migration pending.
- **`Portfolio`:** React 19 + Vite 8 + Tailwind v4 SPA on GitHub Pages embedding the `portfolio`-locked Shadow DOM widget. Completed `404.html` (`aa705b8`), `chat-widget.js` SSE fix (`5802f41`), copy/metrics cleanup (`e5ca642`), bilingual EN/ES i18n, and **0 `oxlint` warnings** + CI lint gate (`cc49be7`). Google Doc `"Portfolio Context (Portfolio)"` updated (2026-12-26). Remaining tech debt: partial Spanish copy in remaining case studies, hardcoded UI strings/hex values, duplicate `id: 5` in `web-scraping.js`, no automated UI tests.
