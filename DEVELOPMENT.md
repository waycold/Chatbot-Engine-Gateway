# DEVELOPMENT.md — Chatbot-Engine-Gateway

> **Context-isolation rule:** Read sibling-project status **ONLY** from this file for orientation; never scan or edit sibling repository folders unless explicitly instructed by the user.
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

## Live State

- Clean branch `fix/agent-isolation-and-routing` with all Stage-A and Stage-B hardening commits verified locally (`690 passed`, `mypy` 0 errors, targeted `ruff` clean, Node SSE `5/5`).

## Prioritized Stage-B Backlog (Open)

1. **`[Medium]` Windows latency on `scripts/verify_rag_offline.py`** — `http://127.0.0.1:9` causes ~2s TCP SYN timeouts per call (~60s+ total on Windows vs instant `ECONNREFUSED` on Linux CI); switch to fast-fail transport/short timeout.
2. **`[Medium]` Broader `mypy` & `ruff` baseline cleanup** — Remaining pre-existing `mypy` errors outside `app/schemas app/core app/api` (in `app/services/django_api.py` and `app/agents/` `process_stream` overrides) and gradual repo-wide `ruff` burn-down.
3. **`[Blocked on Django]` Best-Seller Product Ranking (`TODO(hallazgo-D)`)** — Do not add `dimension="product"` or `sort_by` in `app/agents/tools.py` without coordinated `ecommerce_Django` deployment.

## Shared Contracts Summary

Full wire specification lives in [`docs/FEATURE_MAP.md`](./docs/FEATURE_MAP.md):
- **Public / Widget (`ecommerce_Django` & `Portfolio`):** `POST /api/v1/chat`, `POST /api/v1/chat/stream` (exact SSE frame sequence + `event: error`), `GET /api/v1/chat/agents`, `GET/DELETE /api/v1/chat/history/{session_id}` (`404` on unowned), `GET /health`, `GET /health/details`, `GET /ping`.
- **Inbound Internal (`X-Internal-Secret`):** `POST /api/v1/internal/embeddings/{wake,process-pending}`, `GET /api/v1/internal/embeddings/status`, `GET /api/v1/internal/search/stats`.
- **Outbound Django (`X-Internal-Secret`):** `validate-token`, `vector-search`, `items/verify`, `facets`, `embeddings/{pending,upsert,mark-error}`, and `data/catalog_fixture.json` (7 required keys).

## Ecosystem Snapshot (Sibling Projects — Read-Only Orientation)

- **`ecommerce_Django`:** Django 5.2 LTS + Neon Postgres/`pgvector`; 19 `/api/v1/internal/` endpoints live (364 tests). Migrating `Scenario Lab` and `AI Copilot` views to Vanilla charcoal design system; `Order.shipping_cost` migration `0003`.
- **`Portfolio`:** React 19 + Vite 8 + Tailwind v4 SPA on GitHub Pages embedding the `portfolio`-locked Shadow DOM widget. Mixed ES/EN copy and stale stats in `src/data/projects/{chatbot,ecommerce}.js`, 9 `oxlint` warnings, no automated UI tests.
