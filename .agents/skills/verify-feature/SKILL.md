---
name: verify-feature
description: Verifies Gateway changes through deterministic lint, typing, contract tests, error-path checks, and the full pytest suite. Use when validating a bug fix, feature change, API contract update, or pre-merge branch state in Chatbot-Engine-Gateway.
---

# Verify Feature (`Chatbot-Engine-Gateway`)

## Mandatory TDD Bug Rule

Before fixing **any** bug, write a failing regression test first using mocked/fake LLMs and `httpx.MockTransport` (zero live network calls): **Red -> Green -> Refactor**.

## Verification Procedure

Run commands from the repository root in Windows PowerShell 5.1 (use `;` instead of `&&` / `||`, and check `$LASTEXITCODE`):

1. **Lint changed or affected Python files (never run repo-wide `ruff format`):**
   ```powershell
   .\venv\Scripts\python.exe -m ruff check <changed-paths>
   ```
2. **Type-check strict modules:**
   ```powershell
   .\venv\Scripts\python.exe -m mypy app/schemas app/core app/api
   ```
3. **Run contract, security, and error-path tests** (validating `401`, `403`, `404`, `422`, `429`, `500`, `504`, and SSE `event: error` frames):
   ```powershell
   .\venv\Scripts\python.exe -m pytest tests/test_cross_repo_contracts.py tests/test_api_chat.py tests/test_sse_tool_events.py tests/test_agent_authorization_api.py tests/test_chat_security.py -q
   ```
4. **Run the full test suite:**
   ```powershell
   .\venv\Scripts\python.exe -m pytest -q
   ```
5. **Optional offline RAG smoke check** (note: ~60s+ on Windows due to `127.0.0.1:9` TCP SYN timeouts; fast on Linux CI):
   ```powershell
   .\venv\Scripts\python.exe scripts\verify_rag_offline.py
   ```

## Exit Criteria

- Zero unexpected failures in `ruff check` and `mypy` on edited files.
- All contract, security, error-case, and full-suite pytest tests pass.
- Report exact command outputs, exit codes, and any pre-existing baseline warnings separately.
