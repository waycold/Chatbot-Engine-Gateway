"""Rate limiting infrastructure for the public, LLM-backed chat endpoints.

`POST /api/v1/chat` and `POST /api/v1/chat/stream` are intentionally public (no
internal-secret gate, no auth token required -- product decision). The only cost/abuse
control for those two endpoints is REAL rate limiting, implemented here with
`slowapi` (a thin FastAPI/Starlette wrapper around the `limits` library).

WHY A MODULE-LEVEL SINGLETON
-----------------------------
`slowapi`'s `@limiter.limit(...)` decorator binds a route's limits to the EXACT
`Limiter` instance it was created from at *decoration time* (see
`slowapi.extension.Limiter._Limiter__limit_decorator`, which registers into
`self._route_limits` / `self._dynamic_route_limits` keyed by the decorated
function's `__module__.__name__`). Decoration happens once, when
`app/api/v1/chat.py` is first imported by the Python process -- long before any
`create_application()` call. A limiter created fresh inside `create_application()`
would therefore never actually be the object the decorators reference. `limiter`
below is a plain module-level object for exactly this reason, not a stylistic
choice, and it is why `reset_rate_limiter()` (see below) is necessary for tests.

WHY THE LIMIT VALUES ARE CALLABLES, NOT PLAIN STRINGS
-------------------------------------------------------
`@limiter.limit("20/minute")` (a bare string) is parsed ONCE, at decoration time.
`@limiter.limit(some_callable)` is treated by slowapi as dynamic and re-invoked on
EVERY request (see `slowapi.wrappers.LimitGroup.__iter__`). `chat_rate_limit_value`
and `chat_rate_limit_per_ip_value` below are callables for exactly this reason: it
lets a test (or a live ops change) raise/lower the ceiling via a plain
`monkeypatch.setattr(settings, "RATE_LIMIT_CHAT_PER_MINUTE", <n>)` / editing the env
var, with no app restart and no decorator re-registration.

GRACEFUL REDIS DEGRADATION
---------------------------
`_build_storage_uri()` mirrors the style of
`app.services.memory.RedisMemoryService.init_pool`: a short-timeout, synchronous
PING against `settings.REDIS_URL` decides, once, whether the limiter's storage
backend is Redis (shared/durable across Gateway replicas) or an in-process
`MemoryStorage` (works, but per-process and non-shared -- the same "degraded but
alive" tradeoff `RedisMemoryService` already accepts). This check runs at *import*
time rather than inside the async `lifespan` hook, because the `Limiter` (and its
storage) must exist before the decorators in `chat.py` are applied at import --
slowapi has no supported way to swap a route's storage backend later. As a second,
independent safety net, `in_memory_fallback_enabled=True` also lets slowapi itself
fail over automatically if a *reachable-at-startup* Redis later drops mid-flight.
"""
import json
import logging
from typing import Optional

from fastapi import Request
from slowapi import Limiter
from slowapi.util import get_remote_address

from app.core.config import settings

logger = logging.getLogger("ai_gateway.rate_limit")


def _build_storage_uri() -> str:
    """Probes Redis reachability and returns the `limits`-storage URI to use.

    Uses the plain (synchronous) `redis` client -- already a hard dependency via
    `redis>=5.0.0` in requirements.txt for `RedisMemoryService` -- because this runs
    at module-import time, outside of any event loop. A short timeout keeps an
    unreachable Redis from meaningfully slowing down application/test startup.
    """
    try:
        import redis as redis_sync

        probe = redis_sync.from_url(
            settings.REDIS_URL,
            socket_timeout=0.3,
            socket_connect_timeout=0.3,
            retry_on_timeout=False,
        )
        try:
            probe.ping()
        finally:
            probe.close()
        logger.info("Rate limiter using Redis-backed storage at %s", settings.REDIS_URL)
        return settings.REDIS_URL
    except Exception as exc:
        logger.warning(
            "Could not reach Redis at %s for rate limiting (%s). Falling back to an "
            "in-process, in-memory rate limit store (per-process only, not shared "
            "across Gateway replicas) rather than failing application startup.",
            settings.REDIS_URL,
            exc,
        )
        return "memory://"


def session_or_ip_key(request: Request) -> str:
    """Rate-limit key: the caller's `session_id` when it can be recovered, else IP.

    This is the PRIMARY limiter's key function -- "por identidad de sesión, no solo
    por IP" per product requirement. The secondary/backstop limiter always keys on
    IP directly via `slowapi.util.get_remote_address` (passed explicitly as that
    decorator's own `key_func`).

    WHY A SYNCHRONOUS FUNCTION CAN READ THE JSON BODY: slowapi calls `key_func`
    synchronously (`lim.key_func(request)`, never awaited -- see
    `Limiter._Limiter__evaluate_limits`), but reading a fresh ASGI request body is
    inherently async. The trick: `chat_completion` / `chat_stream` both declare a
    `ChatRequest` body parameter, so FastAPI's own dependency resolution has ALREADY
    awaited `request.body()` -- which Starlette caches on `request._body` -- before
    ever invoking the decorated endpoint (and therefore before this key_func runs).
    This reads that cache; it never re-reads the ASGI stream itself, so normal body
    parsing downstream is completely unaffected.

    Deliberately defensive: slowapi does NOT swallow a key_func's exceptions by
    default (`Limiter._check_request_limit` re-raises unless `swallow_errors=True`),
    so any failure here (missing/malformed body, an unexpected Starlette internal
    shape) falls back to the IP address instead of raising -- a raise would 500
    every single request to a PUBLIC endpoint, which is a far worse outcome than an
    imprecise rate-limit key.
    """
    try:
        raw_body: Optional[bytes] = getattr(request, "_body", None)
        if raw_body:
            data = json.loads(raw_body)
            session_id = data.get("session_id") if isinstance(data, dict) else None
            if isinstance(session_id, str) and session_id.strip():
                return f"session:{session_id.strip()}"
    except Exception:
        logger.debug("session_or_ip_key: falling back to IP-based key.", exc_info=True)
    return f"ip:{get_remote_address(request)}"


def chat_rate_limit_value() -> str:
    """Dynamic primary limit string, re-read from Settings on every request."""
    return f"{settings.RATE_LIMIT_CHAT_PER_MINUTE}/minute"


def chat_rate_limit_per_ip_value() -> str:
    """Dynamic secondary (per-IP backstop) limit string, re-read on every request."""
    return f"{settings.RATE_LIMIT_CHAT_PER_MINUTE_PER_IP}/minute"


# Module-level singleton -- see the module docstring for why this must not be
# constructed inside `create_application()`.
limiter = Limiter(
    key_func=session_or_ip_key,
    storage_uri=_build_storage_uri(),
    in_memory_fallback_enabled=True,
    # `headers_enabled` stays off deliberately: each stacked `@limiter.limit(...)` on
    # a route (see chat.py -- one session-keyed, one IP-keyed) injects its own
    # X-RateLimit-* headers independently, so turning this on would emit duplicate,
    # confusing header values rather than one coherent set. Nothing in this project
    # depends on those headers; the 429 status code and JSON body are what callers
    # (and the tests) actually check.
    headers_enabled=False,
    strategy="fixed-window",
)


def reset_rate_limiter() -> None:
    """Clears every counted hit in the limiter's currently active storage backend.

    FOR TESTS ONLY. `limiter` above is a process-wide singleton (see module
    docstring), so hits accumulate for the lifetime of the whole pytest process --
    without an explicit reset, one test's deliberate limit-busting traffic can trip
    an unrelated, later test's assertions against the very same real endpoints.

    Usage (see `tests/test_chat_security.py` for the full pattern): call this in an
    `autouse=True` fixture, both before AND after each test in any module that
    exercises `POST /chat` or `POST /chat/stream` more than a couple of times:

        @pytest.fixture(autouse=True)
        def _isolated_rate_limiter_state():
            reset_rate_limiter()
            yield
            reset_rate_limiter()

    To raise (or effectively disable) a limit for a single test instead of
    resetting hit counts, monkeypatch the Settings field directly -- both limit
    values are re-read fresh on every request (see `chat_rate_limit_value` /
    `chat_rate_limit_per_ip_value` above), so this takes effect immediately with no
    app restart:

        monkeypatch.setattr(settings, "RATE_LIMIT_CHAT_PER_MINUTE", 100_000)
        monkeypatch.setattr(settings, "RATE_LIMIT_CHAT_PER_MINUTE_PER_IP", 100_000)
    """
    try:
        limiter.reset()
    except Exception:
        logger.debug("Rate limiter storage reset failed/unsupported; ignoring.", exc_info=True)
