# FEATURE_MAP.md — Chatbot-Engine-Gateway

Maps all 9 feature domains to primary modules and test suites, and documents the cross-repo API contracts consumed or called by the Gateway.

## Feature Domain Map

| # | Domain | Primary Modules | Primary Tests |
| :--- | :--- | :--- | :--- |
| 1 | **Chat & SSE Streaming** | `app/api/v1/chat.py`, `app/schemas/payload.py`, `frontend/chat-widget.js`, `frontend/app.js`, `frontend/index.html`, `frontend/demo.html`, `frontend/styles.css` | `tests/test_api_chat.py`, `tests/test_sse_tool_events.py`, `tests/test_schemas.py`, `tests/test_cross_repo_contracts.py` |
| 2 | **Multi-Agent Routing & Tool Loop** | `app/agents/dispatcher.py`, `app/agents/base.py`, `app/agents/ecommerce.py`, `app/agents/portfolio.py`, `app/agents/analytics.py`, `app/agents/tools.py`, `app/agents/exceptions.py` | `tests/test_agents.py`, `tests/test_dispatcher_routing.py`, `tests/test_tool_loop.py` |
| 3 | **Auth, 3-Layer Tool Authorization & Security** | `app/core/security.py`, `app/agents/dispatcher.py`, `app/agents/analytics.py`, `app/agents/tools.py`, `app/api/v1/chat.py`, `app/services/django_api.py` | `tests/test_tool_authorization.py`, `tests/test_agent_authorization_api.py`, `tests/test_chat_security.py` |
| 4 | **Configuration & Rate Limiting** | `app/core/config.py`, `app/core/rate_limit.py`, `app/main.py` | `tests/test_config.py`, `tests/test_chat_security.py` |
| 5 | **LLM Client & Streaming** | `app/services/llm_client.py` | `tests/test_services.py`, `tests/test_api_chat.py` |
| 6 | **Session Memory & Agent Isolation** | `app/services/memory.py` | `tests/test_services.py`, `tests/test_chat_security.py` |
| 7 | **RAG, Embeddings & External Context** | `app/services/embeddings.py`, `app/services/catalog_search.py`, `app/services/knowledge_base.py`, `data/catalog_fixture.json`, `scripts/verify_rag_offline.py`, `scripts/calibrate_token_ratio.py` | `tests/test_embeddings.py`, `tests/test_catalog_search.py`, `tests/test_knowledge_base.py`, `tests/test_calibrate_token_ratio.py`, `tests/test_cross_repo_contracts.py` |
| 8 | **Internal Ops (Embeddings Outbox & Search Stats)** | `app/api/v1/internal_embeddings.py`, `app/api/v1/internal_search.py`, `scripts/keep_alive.py`, `.github/workflows/keep_alive.yml` | `tests/test_internal_embeddings.py`, `tests/test_search_stats.py`, `tests/test_cross_repo_contracts.py` |
| 9 | **Health, Django Client & Container Infra** | `app/main.py`, `app/services/django_api.py`, `Dockerfile`, `.dockerignore`, `render.yaml`, `scripts/render_entrypoint.sh` | `tests/test_health.py`, `tests/test_docker_and_infra.py`, `tests/test_services.py`, `tests/test_cross_repo_contracts.py` |

## Cross-Repo API Contracts

### 1. Public & Widget Contracts (consumed by `ecommerce_Django` & `Portfolio`)

| Method & Path | Auth / Protection | Contract & Response Shape |
| :--- | :--- | :--- |
| `POST /api/v1/chat` | Public; `slowapi` session + IP limits; mints `chat_session_owner` `HttpOnly` cookie on first use | Body: `ChatRequest` (`agent_id`, `session_id`, `message`, optional `stream`, `user_token`, `context`). Response `200`: `ChatResponse` (`agent_id`, `session_id`, `message`, `metadata`). Errors: `401`/`403` auth, `404` unknown agent, `422` validation, `429` rate limit, `500` LLM/internal, `504` timeout. |
| `POST /api/v1/chat/stream` | Public; `slowapi` session + IP limits; mints `chat_session_owner` `HttpOnly` cookie on first use | Content-Type `text/event-stream`. Exact SSE wire sequence: optional named progress frames (`event: tool_start`, `event: tool_end` with `data` JSON including `agent_id`, `session_id`) -> anonymous `data: <StreamTokenChunk>` frames with `done: false` -> closing anonymous `data: <StreamTokenChunk>` with `token: ""`, `done: true`, `metadata` (`total_tokens_yielded`, `latency_ms`, `agent_name`) -> `data: [DONE]`. Mid-stream error emits `event: error` with `data: {"error": ..., "status_code": 429\|504\|500, "done": true}`. |
| `GET /api/v1/chat/agents` | Public | `200`: `AgentListResponse` (`{"agents": [{"agent_id", "name", "description", "capabilities"}, ...]}`). |
| `GET /api/v1/chat/history/{session_id}` | Requires matching `chat_session_owner` `HttpOnly` cookie | `200`: `SessionHistoryResponse` (`session_id`, `messages`, `total_messages`). Returns **`404`** (never `403`) on missing, mismatched, or unknown session. |
| `DELETE /api/v1/chat/history/{session_id}` | Requires matching `chat_session_owner` `HttpOnly` cookie | `200`: `ClearHistoryResponse` (`status`, `session_id`, `message`). Returns **`404`** (never `403`) on missing, mismatched, or unknown session. |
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
| `GET /api/v1/internal/catalog/facets/` | Query param `facet` (`"category" \| "brand" \| "both"`) | `{"status", "facet", "categories": list[str], "brands": list[str]}` (key presence matches requested facet). |
| `GET /api/v1/internal/catalog/embeddings/pending/` | Query param `limit` | `{"status", "count", "tasks": [{"task_id", "item_id", "text", "content_hash"}, ...]}`. |
| `POST /api/v1/internal/catalog/embeddings/upsert/` | `{"item_id", "task_id", "vector", "content_hash", "model_name"}` | `{"status", "task_id", "item_id", "dimensions"}`. |
| `POST /api/v1/internal/catalog/embeddings/mark-error/` | `{"task_id", "error"}` | `{"status", "task_id", "marked": "error"}`. |
| `GET /api/v1/internal/store/policies/` | Optional `If-None-Match` header | `200`: `{"content": str, "updated_at": str, "etag": str}` (or plain Markdown) with `ETag`; `304 Not Modified` on cache hit. Cached via TTL in `KnowledgeBaseService`; returns `None` on failure (no hardcoded fallback). |
| **External Portfolio Context (`PORTFOLIO_CONTEXT_URL`)** | Public HTTPS `GET` (no `X-Internal-Secret`), optional `If-None-Match` | `200`: Markdown or JSON (`{"content": str}` or structured JSON) with `ETag`; `304 Not Modified` on cache hit. Independent of Django; returns `None` on failure (no hardcoded fallback). |
| **Additional Django Endpoints** | `POST .../embeddings/similar/`, `POST .../semantic-search/`, `GET .../catalog/search/` (fallback `/api/products/`), `GET .../catalog/items/{id}/`, `GET .../catalog/reviews-summary/`, `GET .../analytics/{query,margins,funnel,metrics}/`, `GET .../inventory/health/`, `GET .../customers/insights/`, `POST .../query/raw-read/`, `GET .../internal/health/` | Used by specialized tools and `/health/details`. |

### 4. Shared Catalog Fixture Contract (`data/catalog_fixture.json`)

Single mock catalog source for Gateway development and offline tests. Every item in `items` MUST expose all **7 required keys**: `id`, `title`, `slug`, `price`, `stock`, `brand`, `category` (`name` is deprecated).
