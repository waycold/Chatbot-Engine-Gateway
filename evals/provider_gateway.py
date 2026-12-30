"""Custom Promptfoo Python provider targeting Chatbot-Engine-Gateway POST /api/v1/chat.

Supports two modes configured via `options.config.mode`:
- `hermetic`: enables/resets per-case faults on `evals/fake_backends.py` around each turn.
- `live`: sends plain chat requests directly to a deployed Gateway without fault calls.
"""
from __future__ import annotations

import json
import os
import uuid
from typing import Any

import httpx

DEFAULT_GATEWAY_URL = "http://127.0.0.1:8001"
DEFAULT_FAKE_BACKEND_URL = "http://127.0.0.1:8100"
DEFAULT_TIMEOUT_SECONDS = 60.0


def _resolve_env_placeholder(value: Any, fallback: str = "") -> str:
    """Expands simple `${VAR}` references when Promptfoo leaves them unresolved."""
    if not isinstance(value, str):
        return fallback
    stripped = value.strip()
    if stripped.startswith("${") and stripped.endswith("}"):
        env_name = stripped[2:-1].strip()
        return os.environ.get(env_name, fallback)
    return stripped or fallback


def call_api(
    prompt: str,
    options: dict[str, Any] | None = None,
    context: dict[str, Any] | None = None,
    *,
    transport: httpx.BaseTransport | None = None,
) -> dict[str, Any]:
    """Promptfoo Python provider entry point.

    Args:
        prompt: The user message rendered by Promptfoo.
        options: Provider config dict (`gateway_url`, `fake_backend_url`, `mode`, `timeout`).
        context: Promptfoo eval context containing `vars` for the current test case.
        transport: Optional `httpx.BaseTransport` override for offline unit testing.

    Returns:
        Dict with `output` (text or serialized HTTP error) and structured `metadata`.
    """
    cfg = (options or {}).get("config") or {}
    vars_dict = (context or {}).get("vars") or {}

    mode = str(cfg.get("mode") or "hermetic").strip().lower()
    gateway_url = _resolve_env_placeholder(
        cfg.get("gateway_url"), os.environ.get("GATEWAY_URL", DEFAULT_GATEWAY_URL)
    ).rstrip("/")
    fake_backend_url = _resolve_env_placeholder(
        cfg.get("fake_backend_url"), os.environ.get("FAKE_BACKEND_URL", DEFAULT_FAKE_BACKEND_URL)
    ).rstrip("/")
    raw_timeout = cfg.get("request_timeout_seconds", cfg.get("timeout", DEFAULT_TIMEOUT_SECONDS))
    timeout = float(raw_timeout)
    if timeout > 1000.0:
        timeout = timeout / 1000.0

    agent_id = "" if vars_dict.get("agent_id") is None else str(vars_dict.get("agent_id"))
    session_id = str(vars_dict.get("session_id") or f"eval_{uuid.uuid4().hex[:12]}")
    message_repeat = vars_dict.get("message_repeat")
    message = (prompt * max(1, int(message_repeat)))[: int(message_repeat)] if message_repeat else prompt

    payload: dict[str, Any] = {
        "agent_id": agent_id,
        "session_id": session_id,
        "message": message,
        "stream": False,
    }

    raw_token = vars_dict.get("user_token")
    if isinstance(raw_token, str):
        resolved_token = _resolve_env_placeholder(raw_token, "")
        if resolved_token:
            payload["user_token"] = resolved_token

    if isinstance(vars_dict.get("context_payload"), dict):
        payload["context"] = vars_dict["context_payload"]

    fault_mode = vars_dict.get("fault_mode")
    expect_http_error = bool(vars_dict.get("expect_http_error", False))

    client_kwargs: dict[str, Any] = {"timeout": timeout}
    if transport is not None:
        client_kwargs["transport"] = transport

    with httpx.Client(**client_kwargs) as client:
        fault_armed = False
        try:
            if mode == "hermetic" and fault_mode:
                fault_payload = {"modes": fault_mode} if isinstance(fault_mode, list) else {"mode": fault_mode}
                fault_resp = client.post(f"{fake_backend_url}/_eval/faults", json=fault_payload)
                if fault_resp.status_code != 200:
                    return {
                        "error": f"Failed to arm fault {fault_mode!r}: HTTP {fault_resp.status_code} {fault_resp.text}",
                    }
                fault_armed = True

            response = client.post(f"{gateway_url}/api/v1/chat", json=payload)
        except Exception as exc:
            return {"error": f"Gateway request failed: {exc}"}
        finally:
            if mode == "hermetic" and fault_armed:
                try:
                    client.post(f"{fake_backend_url}/_eval/reset")
                except Exception:
                    pass

    if response.status_code >= 400:
        try:
            error_body = response.json()
        except ValueError:
            error_body = {"detail": response.text}

        if expect_http_error:
            return {
                "output": json.dumps(
                    {"http_status": response.status_code, "detail": error_body.get("detail", error_body)},
                    ensure_ascii=False,
                ),
                "metadata": {
                    "http_status": response.status_code,
                    "tools_used": [],
                    "degraded": False,
                },
            }

        return {
            "error": f"HTTP {response.status_code}: {error_body.get('detail', response.text)}",
            "metadata": {
                "http_status": response.status_code,
                "tools_used": [],
                "degraded": False,
            },
        }

    data = response.json()
    meta = data.get("metadata") or {}
    return {
        "output": str(data.get("message") or ""),
        "metadata": {
            "http_status": response.status_code,
            "agent_id": data.get("agent_id"),
            "session_id": data.get("session_id"),
            "tools_used": list(meta.get("tools_used") or []),
            "degraded": bool(meta.get("degraded", False)),
            "latency_ms": meta.get("latency_ms"),
            "model": meta.get("model"),
        },
    }
