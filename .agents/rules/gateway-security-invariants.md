---
trigger: glob
globs: "app/agents/**, app/api/**, app/core/**, app/services/django_api.py, tests/conftest.py"
---

# Gateway Security Invariants

## 3-Layer Fail-Closed Tool Authorization

1. **Routing gate:** `AgentDispatcher._authorize_agent` raises `AgentAuthorizationError` (`401` on missing/invalid token, `403` on non-staff). Never silently downgrade an unauthorized analytics request to another agent.
2. **Schema gate:** `BaseAgent.get_tool_declarations` hides `execute_raw_sql_sandbox` unless the current turn's token validated as staff.
3. **Dispatch allowlist:** `execute_tool(..., allowed_tools=...)` enforces a server-side allowlist before executing any tool.
- **Staff predicate:** Use strict identity comparison (`is_staff is True or is_superuser is True`) — never truthiness and never invented role strings.

## Auth Fallbacks & Session Ownership

- `DjangoAPIService.validate_user_token` MUST fail closed whenever Django is unreachable or returns a non-200 response. Never grant privileged flags from fallback paths.
- `GET/DELETE /api/v1/chat/history/{session_id}` requires the `chat_session_owner` `HttpOnly` cookie and MUST return `404` (never `403`) on missing, mismatched, or unknown sessions.
- Every `/api/v1/internal/*` route MUST enforce `Depends(verify_internal_api_secret)`.

## Health Endpoint Split

- Keep `render.yaml` `healthCheckPath: /health` superficial (liveness only, zero dependency calls).
- Keep `/health/details` as the strict `AND` of Redis + Django + `GEMINI_API_KEY`.

## Test Environment Pinning (`tests/conftest.py`)

- Keep direct `os.environ[...] = ...` assignments (never `setdefault`) **above all `app.*` imports**.
- Preserve the environment-leak tripwire and all `autouse=True` reset fixtures (`_auth_status_var`, `DjangoAPIService`, `RedisMemoryService`, `reset_rate_limiter()`, `_SEARCH_OUTCOME_COUNTS`).
- `settings` and `limiter` bind at import time; mutating env vars later has no effect.

## Backend Boundary (`TODO(hallazgo-D)`)

- `hallazgo-D` (`dimension="product"` -> `group_by="product"`, `sort_by`, `order_by`) is now wired in `app/agents/tools.py` matching `ecommerce_Django` (`analytics/query/` and `analytics/margins/`).
- Do **not** add further new analytics endpoints or query parameters in `app/agents/tools.py` without coordinated deployment and contract handoff via `ecommerce_Django/DEVELOPMENT.md`.
