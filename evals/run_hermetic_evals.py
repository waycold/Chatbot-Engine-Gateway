#!/usr/bin/env python3
"""One-command launcher for hermetic live-LLM Promptfoo evaluations.

Starts two local subprocesses:
1. `evals.fake_backends:app` on port 8100 (deterministic Django + Portfolio origin).
2. `app.main:app` on port 8001 (real Gateway wired to the fake backends and real Gemini).

Waits for `/health` on both servers, runs Promptfoo against `evals/promptfooconfig.yaml`
(unless `--check-only` is passed), and cleanly terminates both subprocesses on exit.
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import httpx

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_FAKE_PORT = 8100
DEFAULT_GATEWAY_PORT = 8001
DEFAULT_INTERNAL_SECRET = "eval-internal-secret-local"


def _wait_for_health(url: str, label: str, timeout_seconds: float = 25.0) -> None:
    deadline = time.monotonic() + timeout_seconds
    last_error = "not started"
    with httpx.Client(timeout=2.0) as client:
        while time.monotonic() < deadline:
            try:
                resp = client.get(url)
                if resp.status_code == 200:
                    return
                last_error = f"HTTP {resp.status_code}"
            except Exception as exc:
                last_error = str(exc)
            time.sleep(0.25)
    raise RuntimeError(f"{label} did not become healthy at {url} within {timeout_seconds}s ({last_error}).")


def _terminate_process(proc: subprocess.Popen[bytes] | None) -> None:
    if proc is None or proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=5.0)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=5.0)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run hermetic live-LLM Promptfoo evaluations.")
    parser.add_argument(
        "--check-only",
        action="store_true",
        help="Start fake backends and Gateway, verify /health on both, and exit without invoking Promptfoo.",
    )
    parser.add_argument("--fake-port", type=int, default=DEFAULT_FAKE_PORT)
    parser.add_argument("--gateway-port", type=int, default=DEFAULT_GATEWAY_PORT)
    args, extra_promptfoo_args = parser.parse_known_args(argv)

    fake_url = f"http://127.0.0.1:{args.fake_port}"
    gateway_url = f"http://127.0.0.1:{args.gateway_port}"
    python_exe = sys.executable

    base_env = os.environ.copy()
    shared_internal_secret = base_env.get("INTERNAL_API_SECRET") or DEFAULT_INTERNAL_SECRET
    fake_env = base_env.copy()
    fake_env["EVAL_INTERNAL_SECRET"] = shared_internal_secret
    gateway_env = base_env.copy()
    gateway_env.update({
        "ENVIRONMENT": "testing",
        "DEBUG": "false",
        "DJANGO_BACKEND_URL": fake_url,
        "PORTFOLIO_CONTEXT_URL": f"{fake_url}/portfolio/context.md",
        "INTERNAL_API_SECRET": shared_internal_secret,
        "ENABLE_MOCK_FALLBACK": "false",
        "ENABLE_TOOL_CALLING": "true",
        "DEFAULT_MODEL": "gemini-3.5-flash-lite",
        "MAX_TOOL_ITERATIONS": "3",
        "RATE_LIMIT_CHAT_PER_MINUTE": "1000",
        "RATE_LIMIT_CHAT_PER_MINUTE_PER_IP": "1000",
        "ECOMMERCE_POLICIES_CACHE_TTL_SECONDS": "0",
        "PORTFOLIO_CONTEXT_CACHE_TTL_SECONDS": "0",
        "CATALOG_FACETS_TTL_SECONDS": "0",
    })
    if args.check_only and not gateway_env.get("GEMINI_API_KEY"):
        gateway_env["GEMINI_API_KEY"] = "eval-check-only-placeholder"

    fake_proc: subprocess.Popen[bytes] | None = None
    gateway_proc: subprocess.Popen[bytes] | None = None

    try:
        print(f"[evals] Starting fake backends on {fake_url} ...")
        fake_proc = subprocess.Popen(
            [
                python_exe, "-m", "uvicorn", "evals.fake_backends:app",
                "--host", "127.0.0.1", "--port", str(args.fake_port),
                "--log-level", "warning",
            ],
            cwd=str(REPO_ROOT),
            env=fake_env,
        )
        _wait_for_health(f"{fake_url}/health", "fake_backends")

        print(f"[evals] Starting Gateway on {gateway_url} ...")
        gateway_proc = subprocess.Popen(
            [
                python_exe, "-m", "uvicorn", "app.main:app",
                "--host", "127.0.0.1", "--port", str(args.gateway_port),
                "--log-level", "warning",
            ],
            cwd=str(REPO_ROOT),
            env=gateway_env,
        )
        _wait_for_health(f"{gateway_url}/health", "gateway")
        print("[evals] Both services are healthy.")

        if args.check_only:
            return 0

        npx_exe = shutil.which("npx")
        if not npx_exe:
            print("[evals] ERROR: 'npx' not found on PATH. Install Node.js to run Promptfoo.", file=sys.stderr)
            return 2

        promptfoo_env = base_env.copy()
        promptfoo_env["GATEWAY_URL"] = gateway_url
        promptfoo_env["FAKE_BACKEND_URL"] = fake_url
        cmd = [
            npx_exe, "--yes", "promptfoo@latest", "eval",
            "-c", str(REPO_ROOT / "evals" / "promptfooconfig.yaml"),
            *extra_promptfoo_args,
        ]
        print(f"[evals] Running: {' '.join(cmd)}")
        completed = subprocess.run(cmd, cwd=str(REPO_ROOT), env=promptfoo_env, check=False)
        return int(completed.returncode)
    finally:
        _terminate_process(gateway_proc)
        _terminate_process(fake_proc)
        print("[evals] Subprocesses stopped.")


if __name__ == "__main__":
    raise SystemExit(main())
