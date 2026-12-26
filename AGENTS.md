# AGENTS.md — Chatbot-Engine-Gateway

Operating instructions for AI coding agents. For active issues, Stage-B backlog, and sibling-project status, read [`DEVELOPMENT.md`](./DEVELOPMENT.md). For domain/contract mapping, read [`docs/FEATURE_MAP.md`](./docs/FEATURE_MAP.md).

## Role, Domains & Isolation
- Work as a **coordinator / tech-lead**: assign **one bounded domain per subagent**: `app/core/` + `app/api/`, `app/agents/`, `app/services/` + `data/`, `frontend/`, or `scripts/` + infra.
- **Serialize edits** (one writer at a time) on `app/core/config.py`, `app/services/django_api.py`, `app/schemas/payload.py`, and `tests/conftest.py`.
- Read sibling status (`ecommerce_Django`, `Portfolio`) **only** from `DEVELOPMENT.md`. In sibling repos, you may edit **only** `DEVELOPMENT.md` to keep cross-project status or contracts updated; never inspect or edit other sibling directories unless explicitly instructed.
- Never read, modify, or clean up `.claude/worktrees/*` or `.env`.

## Mandatory Verification & Quality Gates
- On **any** turn modifying code or config, spawn **both** an independent **Testing / QA subagent** and an independent **Documentation subagent**. Skip both on read-only, report-only, and **documentation-only** turns.
- Mandatory TDD for bug fixes: write a failing regression test first using mocked/fake LLMs and `httpx.MockTransport` (**Red -> Green -> Refactor**).
- Read targeted line ranges (never whole files unnecessarily) for: `app/services/django_api.py`, `scripts/verify_rag_offline.py`, `frontend/{chat-widget.js,styles.css,app.js}`, `tests/{test_tool_authorization.py,test_tool_loop.py,test_services.py}`.

## Documentation Core & Protected Files
- Keep docs consolidated in: `README.md`, `AGENTS.md`, `DEVELOPMENT.md`, and `docs/FEATURE_MAP.md`. Delete stale plans/audits instead of accumulating `.md` files.
- Never delete or repurpose `TEMAS.md` (gitignored study notes) or `"docs"` in `.dockerignore` (asserted by `tests/test_docker_and_infra.py`). Store policies and portfolio context are fetched externally (`GET /api/v1/internal/store/policies/` and `PORTFOLIO_CONTEXT_URL`) with zero hardcoded fallbacks.

## Language & Commits
- **English-only** for all code, docstrings, comments, fixtures, tests, docs, and Conventional Commits (`feat:`, `fix:`, `docs:`, `test:`, `refactor:`, `chore:`).
- Translate stray Spanish text only inside files already being edited. Reply in the user's prompt language.

## Commands (PowerShell 5.1 — use `;`, never `&&`/`||` — & POSIX)

| Task | Windows PowerShell | POSIX |
| :--- | :--- | :--- |
| Dev server | `.\venv\Scripts\python.exe -m uvicorn app.main:app --reload --port 8000` | `uvicorn app.main:app --reload --port 8000` |
| Targeted tests | `.\venv\Scripts\python.exe -m pytest <path> -q` | `pytest <path> -q` |
| Full test suite | `.\venv\Scripts\python.exe -m pytest -q` | `pytest -q` |
| Lint | `.\venv\Scripts\python.exe -m ruff check <paths>` | `ruff check <paths>` |
| Type-check | `.\venv\Scripts\python.exe -m mypy app/schemas app/core app/api` | `mypy app/schemas app/core app/api` |
| Offline RAG gate | `.\venv\Scripts\python.exe scripts\verify_rag_offline.py` | `python scripts/verify_rag_offline.py` |

*(On Windows, `verify_rag_offline.py` hits `http://127.0.0.1:9` causing ~60s+ TCP SYN timeouts; fast `ECONNREFUSED` on Linux CI. Never run repo-wide `ruff format`.)*

## Rules & Skills (Mandatory Reference)
- Security, 3-layer fail-closed auth, cookie `404`, internal secret, health split, `conftest.py` pinning, and `TODO(hallazgo-D)`: [`.agents/rules/gateway-security-invariants.md`](./.agents/rules/gateway-security-invariants.md).
- Embeddings integrity, asymmetric `RETRIEVAL_DOCUMENT`/`RETRIEVAL_QUERY`, separate char budgets, and `catalog_fixture.json` 7-key contract: [`.agents/rules/gateway-rag-and-llm-contracts.md`](./.agents/rules/gateway-rag-and-llm-contracts.md).
- Post-edit hook config: [`.agents/hooks.json`](./.agents/hooks.json) -> [`.agents/hooks/post_edit_check.py`](./.agents/hooks/post_edit_check.py).
- Feature verification skill: [`.agents/skills/verify-feature/SKILL.md`](./.agents/skills/verify-feature/SKILL.md).
