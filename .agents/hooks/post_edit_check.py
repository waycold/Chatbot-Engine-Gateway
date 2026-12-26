"""Antigravity PostToolUse hook for deterministic lint and type checks on edited Python files."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
EXCLUDED_DIRS = {"venv", ".claude", ".pytest_cache"}
MYPY_SCOPES = (
    Path("app") / "schemas",
    Path("app") / "core",
    Path("app") / "api",
)


def _emit(payload: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(payload))
    sys.stdout.flush()


def _extract_target_path(payload: dict[str, Any]) -> Path | None:
    tool_call = payload.get("toolCall")
    if not isinstance(tool_call, dict):
        return None
    args = tool_call.get("args")
    if not isinstance(args, dict):
        return None
    raw_path = args.get("Path") or args.get("path")
    if not isinstance(raw_path, str) or not raw_path.strip():
        return None
    candidate = Path(raw_path)
    if not candidate.is_absolute():
        raw_cwd = payload.get("cwd")
        base_dir = Path(raw_cwd) if isinstance(raw_cwd, str) and raw_cwd.strip() else REPO_ROOT
        candidate = (base_dir / candidate).resolve()
    else:
        candidate = candidate.resolve()
    return candidate


def _is_under_repo(path: Path) -> Path | None:
    try:
        return path.relative_to(REPO_ROOT)
    except ValueError:
        return None


def _run_check(cmd: list[str], timeout_seconds: int) -> tuple[int, str]:
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return 1, f"Timed out after {timeout_seconds}s: {' '.join(cmd[2:])}"
    except Exception as exc:  # pragma: no cover - defensive fail-open wrapper
        return 0, f"Hook check skipped ({exc})"
    combined = (proc.stdout + "\n" + proc.stderr).strip()
    return proc.returncode, combined


def main() -> int:
    try:
        raw_stdin = sys.stdin.read()
        payload = json.loads(raw_stdin) if raw_stdin.strip() else {}
    except Exception:
        _emit({})
        return 0

    if not isinstance(payload, dict) or payload.get("error"):
        _emit({})
        return 0

    target = _extract_target_path(payload)
    if target is None or not target.exists() or not target.is_file() or target.suffix.lower() != ".py":
        _emit({})
        return 0

    rel_path = _is_under_repo(target)
    if rel_path is None or any(part in EXCLUDED_DIRS for part in rel_path.parts):
        _emit({})
        return 0

    failures: list[str] = []

    ruff_code, ruff_out = _run_check(
        [sys.executable, "-m", "ruff", "check", "--no-fix", "--output-format=concise", str(target)],
        timeout_seconds=10,
    )
    if ruff_code != 0 and ruff_out:
        failures.append(f"[ruff]\n{ruff_out}")

    if any(rel_path == scope or scope in rel_path.parents for scope in MYPY_SCOPES):
        mypy_code, mypy_out = _run_check(
            [sys.executable, "-m", "mypy", "--follow-imports=silent", str(target)],
            timeout_seconds=12,
        )
        if mypy_code != 0 and mypy_out:
            failures.append(f"[mypy]\n{mypy_out}")

    if failures:
        message = "Post-edit verification reported issues:\n" + "\n\n".join(failures)
        _emit({"overwriteResult": message[:2000]})
    else:
        _emit({})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
