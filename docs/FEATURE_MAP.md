# FEATURE_MAP.md — Chatbot-Engine-Gateway

Maps all 10 feature domains to primary modules and test suites, and documents the cross-repo API contracts consumed or called by the Gateway.

## Feature Domain Map

| # | Domain | Primary Modules | Primary Tests |
| :--- | :--- | :--- | :--- |
| 1 | **Chat & SSE Streaming** | `app/api/v1/chat.py`, `app/schemas/payload.py`, `app/main.py`, `frontend/src/`, `frontend/build.mjs`, `frontend/package.json`, `frontend/chat-widget.js`, `frontend/app.js`, `frontend/index.html`, `frontend/demo.html`, `frontend/styles.css` | `tests/test_api_chat.py`, `tests/test_sse_tool_events.py`, `tests/test_schemas.py`, `tests/test_cross_repo_contracts.py`, `tests/test_widget_endpoint.py`, `frontend/tests/markdown.test.mjs`, `frontend/tests/sse.test.mjs`, `frontend/tests/widget.test.mjs`, `tests/test_chat_widget_sse.mjs` |
| 2 | **Multi-Agent Routing & Tool Loop** | `app/agents/dispatcher.py`, `app/agents/base.py`, `app/agents/ecommerce.py`, `app/agents/portfolio.py`, `app/agents/analytics.py`, `app/agents/tools.py`, `app/agents/exceptions.py` | `tests/test_agents.py`, `tests/test_dispatcher_routing.py`, `tests/test_tool_loop.py` |
| 3 | **Auth, 3-Layer Tool Authorization & Tier-1 IPI Defenses** | `app/core/security.py`, `app/agents/dispatcher.py`, `app/agents/base.py`, `app/agents/analytics.py`, `app/agents/tools.py`, `app/api/v1/chat.py`, `app/services/django_api.py` | `tests/test_tool_authorization.py`, `tests/test_agent_authorization_api.py`, `tests/test_chat_security.py` |
| 4 | **Configuration & Rate Limiting** | `app/core/config.py`, `app/core/rate_limit.py`, `app/main.py` | `tests/test_config.py`, `tests/test_chat_security.py` |
| 5 | **LLM Client & Streaming** | `app/services/llm_client.py` | `tests/test_services.py`, `tests/test_api_chat.py` |
| 6 | **Session Memory & Agent Isolation** | `app/services/memory.py` | `tests/test_services.py`, `tests/test_chat_security.py` |
| 7 | **RAG, Embeddings & External Context** | `app/services/embeddings.py`, `app/services/catalog_search.py`, `app/services/knowledge_base.py`, `tests/fixtures/catalog_fixture.json`, `scripts/verify_rag_offline.py`, `scripts/calibrate_token_ratio.py` | `tests/test_embeddings.py`, `tests/test_catalog_search.py`, `tests/test_knowledge_base.py`, `tests/test_calibrate_token_ratio.py`, `tests/test_cross_repo_contracts.py` |
| 8 | **Internal Ops (Embeddings Outbox & Search Stats)** | `app/api/v1/internal_embeddings.py`, `app/api/v1/internal_search.py`, `scripts/keep_alive.py`, `.github/workflows/keep_alive.yml` | `tests/test_internal_embeddings.py`, `tests/test_search_stats.py`, `tests/test_cross_repo_contracts.py` |
| 9 | **Health, Django Client & Container Infra** | `app/main.py`, `app/services/django_api.py`, `Dockerfile`, `.dockerignore`, `render.yaml`, `scripts/render_entrypoint.sh` | `tests/test_health.py`, `tests/test_docker_and_infra.py`, `tests/test_widget_endpoint.py`, `tests/test_services.py`, `tests/test_cross_repo_contracts.py` |
| 10 | **LLM Evaluation Harness (Promptfoo)** | `evals/fake_backends.py`, `evals/provider_gateway.py`, `evals/promptfooconfig.yaml`, `evals/promptfooconfig.live.yaml`, `evals/run_hermetic_evals.py`, `evals/datasets/{ecommerce,analytics,portfolio,security_ipi}.yaml` | `tests/test_evals_harness.py` |

## Cross-Repo API Contracts

### 1. Public & Widget Contracts (consumed by `ecommerce_Django` & `Portfolio`)

| Method & Path | Auth / Protection | Contract & Response Shape |
| :--- | :--- | :--- |
| `GET /widget/chat-widget.js` | Public | `200`: serves self-contained `frontend/chat-widget.js` IIFE bundle (`marked` + `DOMPurify`, zero runtime CDN dependencies) with `Content-Type: application/javascript; charset=utf-8`, `Cache-Control: public, max-age=300, must-revalidate`, deterministic quoted SHA-256 `ETag` (first 16 hex chars), `X-Content-Type-Options: nosniff`. Supports `If-None-Match` -> `304 Not Modified` (weak `W/` prefix, comma-separated lists, `*`). Returns `404` JSON `{"detail": "Widget bundle not found."}` if missing. |
| `POST /api/v1/chat` | Public; `slowapi` session + IP limits; mints `chat_session_owner` `HttpOnly` cookie on first use | Body: `ChatRequest` (`agent_id` stripped & strictly validated non-blank — `422` on missing/empty/blank, `404` on unknown/`"auto"`/`"default"`/`"general"`; `session_id`; `message` with `max_length=4000` — `422` on overflow; optional `stream`, `user_token`, `context`). Response `200`: `ChatResponse` (`agent_id`, `session_id`, `message`, `metadata`). Errors: `401`/`403` auth, `404` unknown agent, `422` validation, `429` rate limit, `500` LLM/internal, `504` timeout. |
| `POST /api/v1/chat/stream` | Public; `slowapi` session + IP limits; mints `chat_session_owner` `HttpOnly` cookie on first use | Content-Type `text/event-stream`. Exact SSE wire sequence: optional named progress frames (`event: tool_start`, `event: tool_end` with `data` JSON including `agent_id`, `session_id`) -> anonymous `data: <StreamTokenChunk>` frames with `done: false` -> closing anonymous `data: <StreamTokenChunk>` with `token: ""`, `done: true`, `metadata` (`total_tokens_yielded`, `latency_ms`, `agent_name`) -> `data: [DONE]`. Mid-stream error emits `event: error` with `data: {"error": ..., "status_code": 429\|504\|500, "done": true}`. |
| `GET /api/v1/chat/agents` | Public | `200`: `AgentListResponse` (`{"agents": [{"agent_id", "name", "description", "capabilities"}, ...]}`). |
| `GET /api/v1/chat/history/{session_id}` | Requires matching `chat_session_owner` `HttpOnly` cookie (and `Authorization: Bearer <token>` when authenticated) | `200`: `SessionHistoryResponse` (`session_id`, `messages`, `total_messages`). Scoped per verified `user_id` (`u:<user_id>:<session_id>`) when authenticated; returns **`404`** (never `403`) on missing, mismatched, cross-account, or unknown session. |
| `DELETE /api/v1/chat/history/{session_id}` | Requires matching `chat_session_owner` `HttpOnly` cookie (and `Authorization: Bearer <token>` when authenticated) | `200`: `ClearHistoryResponse` (`status`, `session_id`, `message`). Scoped per verified `user_id` when authenticated; returns **`404`** (never `403`) on missing, mismatched, cross-account, or unknown session. |
| `GET /health` | Public (Render `healthCheckPath`) | `200`: superficial liveness `HealthResponse` (`status: "ok"`, `app_name`, `environment`, `version`; dependency fields `null`). Zero external dependency calls. |
| `GET /health/details` | Public | `200`: `HealthResponse` with `redis_healthy`, `django_healthy`, `gemini_configured`; `status` is strict `AND` (`"ok"` iff all three are `true`, else `"degraded"`). |
| `GET /ping` | Public | `200`: `{"ping": "pong"}`. |

### 2. Inbound Internal Service Contracts (`/api/v1/internal/*`)

Every route requires `X-Internal-Secret` matching `INTERNAL_API_SECRET` via `Depends(verify_internal_api_secret)` (`401` on missing/invalid secret).

| Method & Path | Response Shape |
| :--- | :--- |
| `POST /api/v1/internal/embeddings/wake` | `202`: `{"status": "accepted", "queued": true}` (queues `process_pending_embeddings` as FastAPI `BackgroundTasks`). |
| `POST /api/v1/internal/embeddings/process-pending` | `200`: `{"status": "success"\|"partial"\|"error", "processed": int, "failed": int, "total": int, "elapsed_ms": float}` (plus `error` when pulling pending tasks fails). Optional query param `limit`. |
| `GET /api/v1/internal/embeddings/status` | `200`: `{"status": "ok"\|"error", "pending": int\|null, "batch_limit": int, "model_name": str, "embedding_service_available": bool}` (plus `error` on failure). |
| `GET /api/v1/internal/search/stats` | `200`: `{"status": "ok", "vector_success": int, "lexical_degraded": int, "error": int, "total": int}`. |

### 3. Outbound Gateway -> Django Contracts (`app/services/django_api.py`)

All requests send `X-Internal-Secret` header over a pooled `httpx.AsyncClient`.

| Outbound Endpoint | Request Payload / Params | Normalized / Expected Response |
| :--- | :--- | :--- |
| `POST /api/v1/internal/auth/validate-token/` | `{"token": str}` | Django envelope `{"valid": bool, "user": {"id", "username", "is_staff", "is_superuser"}}` normalized to `{"valid", "user_id", "username", "is_staff", "is_superuser", "error"}`. Always fails closed. |
| `POST /api/v1/internal/catalog/vector-search/` | `{"query_vector": list[float], "query_text": str, "top_k": int, "in_stock_only": bool, optional "min_price", "max_price", "category", "brand"}` | `{"status", "query", "top_k", "count", "items": [...], "engine": "pgvector"}`; items shaped to canonical catalog contract. |
| `POST /api/v1/internal/catalog/items/verify/` | `{"item_ids": list[int]}` and/or `{"slugs": list[str]}` | `{"status", "checked_at", "items": [...], "not_found": [...]}`. |
| `GET /api/v1/internal/catalog/facets/` | Query param `facet` (`"category" \| "brand" \| "both"`) | `{"status", "facet", "categories": list[str], "brands": list[str]}` (key presence matches requested facet). Cached in-process with `CATALOG_FACETS_TTL_SECONDS = 600.0` (`clear_facets_cache()`); caches only HTTP `200` `status == "success"` responses (copy-isolated), slicing `"both"` for `"category"`/`"brand"`. |
| `GET /api/v1/internal/catalog/embeddings/pending/` | Query param `limit` | `{"status", "count", "tasks": [{"task_id", "item_id", "text", "content_hash"}, ...]}`. |
| `POST /api/v1/internal/catalog/embeddings/upsert/` | `{"item_id", "task_id", "vector", "content_hash", "model_name"}` | `{"status", "task_id", "item_id", "dimensions"}`. |
| `POST /api/v1/internal/catalog/embeddings/mark-error/` | `{"task_id", "error"}` | `{"status", "task_id", "marked": "error"}`. |
| `GET /api/v1/internal/store/policies/` | Optional `If-None-Match` header | `200`: `{"content": str, "updated_at": str, "etag": str}` (or plain Markdown) with `ETag`; `304 Not Modified` on cache hit. Cached via TTL in `KnowledgeBaseService`; returns `None` on failure (no hardcoded fallback). |
| **External Portfolio Context (`PORTFOLIO_CONTEXT_URL`)** | Public HTTPS `GET` (no `X-Internal-Secret`), optional `If-None-Match` | `200`: Markdown or JSON (`{"content": str}` or structured JSON) with `ETag`; `304 Not Modified` on cache hit. Independent of Django; returns `None` on failure (no hardcoded fallback). |
| **Additional Django Endpoints** | `POST .../embeddings/similar/`, `POST .../semantic-search/`, `GET .../catalog/search/` (fallback `/api/products/`), `GET .../catalog/items/{id}/`, `GET .../catalog/reviews-summary/`, `GET .../analytics/{query,margins,funnel,metrics}/`, `GET .../inventory/health/`, `GET .../customers/insights/`, `POST .../query/raw-read/`, `GET .../internal/health/` | Used by specialized tools and `/health/details`. |

### 4. Agent Tooling & Tier-1 IPI Defenses

- **Decoupled `PortfolioAgent`:** `BaseAgent.__init__` sets `self.django_service: Optional[DjangoAPIService] = django_service` (`None` unless supplied); `PortfolioAgent` stays 100% decoupled from Django (`self.django_service is None`). Only `EcommerceAgent` and `AnalyticsAgent` wire `get_django_api_service()`.
- **Tool registry (14 total):** 6 catalog RAG tools (`browse_catalog`, `semantic_catalog_search`, `check_stock_and_price`, `find_similar_products`, `list_catalog_facets`, plus customer-safe public `get_product_reviews` calling `get_customer_reviews_summary(..., user_token=None)` with `critical_alerts` stripped) and 8 analytics tools (`query_sales_analytics`, `get_inventory_health`, `get_product_profitability`, `get_conversion_funnel`, `get_customer_reviews_summary`, `get_customer_segmentation`, `lookup_catalog_product`, and staff-gated `execute_raw_sql_sandbox`).
  - `query_sales_analytics` wires `hallazgo-D` params (`dimension="product"` -> `group_by="product"`, `sort_by`, `limit`); `get_product_profitability` wires `sort_by` and `order_by`.
  - `lookup_catalog_product` projects lookup-only fields (`id`, `title`, `slug`, `price`, `stock`, `brand`, `category`, `in_stock`, `currency`), omitting free-text `description` to block catalog IPI into SQL-capable analytics turns.
  - `get_customer_reviews_summary` defaults to `include_raw_text=false`, projecting only a strict allowlist (not denylist) of safe scalar/numeric aggregation fields (`_SAFE_REVIEW_SCALAR_KEYS`, `_SAFE_REVIEW_NUMERIC_MAP_KEYS`) on the Gateway side unless verbatim text is explicitly requested.
- **Pure LLM-driven agent context & PostgreSQL schema grounding:** `EcommerceAgent` injects only external store policies (TTL + `ETag`) and TTL-cached facets (`get_catalog_facets(facet="both")`), prefers `browse_catalog` for general/price-sorted browsing, and instructs searching with `in_stock_only=false` for point-in-time stock/availability queries before verifying live stock and price via `check_stock_and_price`. `AnalyticsAgent` injects current date (`today`, ISO-8601) and read-only `POSTGRES_ANALYTICS_SCHEMA_CONTEXT` (`product_*` PostgreSQL ER tables/columns/FKs, excluding `auth_user.password` & PII) for `execute_raw_sql_sandbox`, reuses `_auth_status_var` from `AgentDispatcher` (direct callers still validate & fail closed returning `[Auth Context]`), and returns `None` when staff is authorized.
- **Anti-fabrication final turn & explicit tool-loop control:** `LLMClientService._build_config()` disables Automatic Function Calling (`AutomaticFunctionCallingConfig(disable=True)`) and only attaches `tool_config` when `tools` is present. When `BaseAgent.run_tool_loop()` reaches `MAX_TOOL_ITERATIONS`, its forced final turn appends `_FINAL_TURN_TOOL_LIMIT_DIRECTIVE` (sanitized via `_INTERNAL_NOTICE_BLOCK_PATTERN`) with `tools=None` and no `tool_config` (avoiding Gemini Developer API `400 INVALID_ARGUMENT` when `tool_config` is sent without `tools`), logs any stray function calls, and falls back to a guarded apology instead of fabricating from partial data.
- **Tier-1 Indirect Prompt Injection (IPI) defenses:**
  1. Fail-closed, allowlist-based `BaseAgent.run_tool_loop` taint-guard (`UNTRUSTED_CONTENT_TOOLS = frozenset({"get_customer_reviews_summary"})` + `_result_contains_untrusted_text()`): when `get_customer_reviews_summary` returns raw user text, any key outside the strict safe scalar/numeric aggregation allowlist (`_SAFE_REVIEW_SCALAR_KEYS` / `_SAFE_REVIEW_NUMERIC_MAP_KEYS`), or any non-numeric nested value, `execute_raw_sql_sandbox` is revoked from `allowed_tools` and `working_declarations`/`tools_payload` for the rest of the turn (including later calls in the same batch); pure allowlisted numeric rating aggregations (`include_raw_text=false`) keep the SQL sandbox enabled.
  2. `ChatRequest.message` enforces `max_length=4000` (`422` on overflow).
  3. Explicit Anti-IPI rules in `EcommerceAgent` (Rule 5) and `AnalyticsAgent` (Rule 8) system instructions.
  4. `BaseAgent._sanitize_output()` strips external Markdown images (`![alt](https://...)` / `//...`). The primary tool-loop path sanitizes `final_text` in full before chunking; the plain streaming fallback sanitizes per chunk (split tags are stripped in persisted memory).
  5. `DjangoAPIService.execute_raw_sql_sandbox()` pre-check enforces `^(?:select|with)\b`, allows at most one trailing `;`, and rejects internal `;`, `--`, `/*`, `*/` in addition to the forbidden keyword blocklist.

### 5. `DjangoAPIService` Catalog Error Semantics

- `DjangoCatalogError(RuntimeError)` distinguishes HTTP `200` empty responses (`search_catalog()` returns `[]`) from total endpoint failure when `ENABLE_MOCK_FALLBACK=False` (raises `DjangoCatalogError`).
- `legacy_lexical_search()` REST fallback forwards `in_stock_only`, `min_price`, `max_price`, and `brand` with `limit = min(max(top_k * 5, 50), 100)`.

### 6. Shared Catalog Fixture Contract (`tests/fixtures/catalog_fixture.json`)

Single mock catalog source for Gateway offline tests and tooling (v2: 18 Amazon-style retail items, 6 categories, 8 brands, OOS items `id: 9` and `id: 12`). Every item in `items` MUST expose all **7 required keys**: `id`, `title`, `slug`, `price`, `stock`, `brand`, `category` (`name` is deprecated).

### 7. LLM Evaluation Harness (`evals/`)

- **`evals/fake_backends.py`:** Deterministic FastAPI origin serving `tests/fixtures/catalog_fixture.json`, Django endpoints + `/portfolio/context.md` with `ETag`/`304`, an in-memory read-only SQLite DB (with PostgreSQL-compatible `information_schema.tables`/`columns` and strict `sql_query` key enforcement), `401`/`403` staff auth on analytics/SQL endpoints, optional `X-Internal-Secret` validation (wired in `evals/run_hermetic_evals.py`), `group_by`-aware `analytics/margins/`, and fault-injection controls (`POST /_eval/faults` for `vector_down`, `catalog_down`, `policies_down`, `portfolio_down`, `ipi_review`, `ipi_description`; `POST /_eval/reset` to clear).
- **`evals/provider_gateway.py`:** Custom Promptfoo Python provider calling `POST /api/v1/chat` in `hermetic` (manages per-case faults on `fake_backends.py`) or `live` mode.
- **Configs, datasets & launcher:** `evals/datasets/{ecommerce,analytics,portfolio,security_ipi}.yaml` (45 cases: `18 + 10 + 5 + 12`), `evals/promptfooconfig.yaml` (hermetic), `evals/promptfooconfig.live.yaml` (12-case live smoke including `live-an-02`, `live-an-03`, `live-an-04`), and `evals/run_hermetic_evals.py` (single-command launcher supporting `--check-only`). Regex assertions use Promptfoo-compatible JS `/.../i.test(output)` (migrated from Python `(?i)`).
- **Offline validation & packaging:** Covered offline by `tests/test_evals_harness.py` and excluded from Docker images via `evals/` in `.dockerignore`.
