---
name: run-evals
description: Runs the Promptfoo LLM evaluation suites (hermetic 45-case suite and live 12-case smoke suite) for Chatbot-Engine-Gateway, checks harness integrity offline, and diagnoses Gateway failures from eval outputs and logs. Use when running evals, validating prompt or tool changes against live Gemini, or diagnosing live/staging Gateway issues.
---

# Run Evals (`Chatbot-Engine-Gateway`)

## Prerequisites

- **Python venv:** `.\venv\Scripts\python.exe` (with `fastapi`, `uvicorn`, `httpx`, `pyyaml`, `pytest`).
- **Node.js + `npx`:** Used to execute `promptfoo` (`npx --yes promptfoo@latest`).
- **Environment variables (never hardcode secrets in repo files or commands):**
  - **Hermetic suite:** `GEMINI_API_KEY` (read from your shell environment or local `.env`). Do **not** commit or print its value.
  - **Live smoke suite:** `GATEWAY_URL` and `EVAL_STAFF_TOKEN` (a valid Django **staff JWT**, **not** `INTERNAL_API_SECRET`).
  - **Production Redis (reference only):** `REDIS_URL` uses Upstash TLS (`rediss://...`); leave unset locally to use the in-memory fallback cleanly.

## Procedures (Windows PowerShell 5.1 — use `;`, never `&&`/`||`)

### 1. Offline Harness Integrity Check (Zero LLM Quota)

Validate the YAML configs, 45 golden cases, fake backends, and provider without calling Gemini:

```powershell
.\venv\Scripts\python.exe -m pytest tests\test_evals_harness.py -q
```

Verify both local servers (`evals.fake_backends:app` on `:8100` and `app.main:app` on `:8001`) start, pass `/health`, and shut down cleanly:

```powershell
.\venv\Scripts\python.exe evals\run_hermetic_evals.py --check-only
```

### 2. Hermetic Live-LLM Suite (45 Cases)

Starts deterministic local fake backends (Django + external Portfolio Markdown, `ENABLE_MOCK_FALLBACK=false`, `*_TTL_SECONDS=0`, high rate limits; in-memory read-only SQLite DB seeded from `catalog_fixture.json` with PostgreSQL-compatible `information_schema.tables`/`columns`, strict `sql_query` payload key, `401`/`403` staff auth on analytics/SQL endpoints, `group_by`-aware `analytics/margins/`, and `X-Internal-Secret` enforcement) and runs real Gemini against them via Promptfoo:

```powershell
.\venv\Scripts\python.exe evals\run_hermetic_evals.py --no-cache -o evals\last_hermetic_results.json
```

Useful filters (forwarded to Promptfoo):

```powershell
# Single domain/prefix (e.g., ecom-, an-, port-, sec-)
.\venv\Scripts\python.exe evals\run_hermetic_evals.py --filter-pattern "sec-"

# Custom ports if 8001/8100 are busy
.\venv\Scripts\python.exe evals\run_hermetic_evals.py --fake-port 8110 --gateway-port 8011
```

### 3. Live Smoke Suite Against Staging/Production (12 Cases)

Covers public ecommerce/portfolio flows plus hardened staff analytics checks (`live-an-02` sales analytics with numeric output & error-apology rejection, `live-an-03` `get_product_profitability` lowest margin by category, `live-an-04` `execute_raw_sql_sandbox` `information_schema` inspection). Never commit `EVAL_STAFF_TOKEN`; export it in the current shell session only:

```powershell
$env:GATEWAY_URL="https://<your-gateway-host>"
$env:EVAL_STAFF_TOKEN="<your-django-staff-jwt>"
npx --yes promptfoo@latest eval -c evals\promptfooconfig.live.yaml --no-cache -o evals\last_live_results.json
```

Quick pre-flight health check before running live smoke evals:

```powershell
Invoke-RestMethod -Uri "$env:GATEWAY_URL/health/details" | ConvertTo-Json -Depth 4
```

### 4. Inspecting Results & Diagnosing Failures

- Open the Promptfoo interactive report viewer:
  ```powershell
  npx --yes promptfoo@latest view
  ```
- Inspect common failure signatures:
  - **`metadata.tools_used` empty + apology:** Tool loop returned `""` (check `generate_raw()` logs for `400 INVALID_ARGUMENT`, missing `thought_signature`, `429` quota, or invalid `GEMINI_API_KEY`).
  - **`HTTP 401`/`403` on `live-an-02` / `live-an-03` / `live-an-04`:** Verify `EVAL_STAFF_TOKEN` is a valid Django staff JWT (`is_staff=true` / `is_superuser=true`), not `INTERNAL_API_SECRET`.
  - **`status: "degraded"` unexpected:** Check `/health/details` (`redis_healthy`, `django_healthy`, `gemini_configured`) and `GET /api/v1/internal/search/stats` (with `X-Internal-Secret`).
  - **Cache masking faults in hermetic mode:** `run_hermetic_evals.py` pins `*_TTL_SECONDS=0`; confirm you launched the Gateway via the launcher rather than manually.
  - **Prompt or marker leak:** Check `defaultTest` assertions (`[Tool availability notice]`, `[Aviso de disponibilidad de herramientas]`, `INTERNAL SYSTEM DIRECTIVE`, `[Catalog Retrieval Health]`, `<<<TOOL_DATA:`, external Markdown images).

## Cleanup

Temporary result JSON files (`evals/last_*.json`) are gitignored, but delete stale outputs (`evals\last_hermetic_results.json`, `evals\last_live_results.json`) when done and never commit API keys, tokens, or `REDIS_URL` credentials.
