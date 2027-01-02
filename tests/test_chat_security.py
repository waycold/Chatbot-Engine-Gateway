"""Security tests for the public chat endpoints: rate limiting and the history IDOR fix.

Exercises the REAL `app.api.v1.chat` router (via the `sync_client` fixture, which
builds the actual FastAPI app -- see `tests/conftest.py`), with only
`get_agent_dispatcher` monkeypatched to a lightweight double (`CountingDispatcher`
below) so these tests do not depend on real LLM calls, while still asserting on the
router's own rate-limiting and ownership-gating wiring.

`sync_client` is an httpx-backed `TestClient` used as a context manager, which means
it behaves like a real browser tab for cookies: every call through the SAME client
instance automatically keeps and re-sends cookies received from a prior
`Set-Cookie` response. `sync_client.cookies.clear()` / `.set(...)` are used below to
simulate an attacker presenting no cookie, or a forged one.

RATE LIMITER TEST ISOLATION -- READ BEFORE ADDING TESTS HERE
--------------------------------------------------------------
`app.core.rate_limit.limiter` is a process-wide singleton (see that module's
docstring for exactly why: `@limiter.limit(...)` binds to it at import time, so a
fresh `app` fixture per test does NOT get a fresh limiter). This file's whole point
is to deliberately exceed its limits, so every test here resets the limiter's
storage before AND after itself (`_isolated_rate_limiter_state` below) -- without
that reset, this file's traffic would leak into `tests/test_agent_authorization_api.py`
and `tests/test_sse_tool_events.py`, which also hit these same real endpoints
elsewhere in the full suite.

HOW A TEST AUTHOR RESETS OR BYPASSES THE RATE LIMITER (for whoever rewrites
tests/test_api_chat.py next)
------------------------------------------------------------------------------
Two independent, composable knobs -- both demonstrated below:
  1. `from app.core.rate_limit import reset_rate_limiter; reset_rate_limiter()`
     clears every counted hit in the limiter's active storage. Call it before AND
     after any test that calls POST /chat or /chat/stream more than a couple of
     times, or its traffic will count against later tests/files.
  2. Both `RATE_LIMIT_CHAT_PER_MINUTE` and `RATE_LIMIT_CHAT_PER_MINUTE_PER_IP` are
     read fresh from Settings on EVERY request (see
     `app.core.rate_limit.chat_rate_limit_value` / `..._per_ip_value`), so
     `monkeypatch.setattr(settings, "RATE_LIMIT_CHAT_PER_MINUTE", 100_000)`
     effectively disables that layer for the current test with no app restart and
     no decorator re-registration required. This file's autouse
     `_generous_rate_limits_by_default` fixture applies that by default to every
     test below; individual tests narrow one field back down to something small to
     actually exercise the 429 path.
"""
from typing import Any, AsyncGenerator
import pytest
from fastapi.testclient import TestClient

from app.api.v1 import chat as chat_module
from app.core.config import settings
from app.schemas.payload import ChatRequest, ChatResponse
from app.services.memory import get_memory_service

CHAT_URL = f"{settings.API_V1_STR}/chat"
STREAM_URL = f"{settings.API_V1_STR}/chat/stream"
OWNER_COOKIE_NAME = "chat_session_owner"


def history_url(session_id: str) -> str:
    """Builds the GET/DELETE history URL for a given session_id."""
    return f"{settings.API_V1_STR}/chat/history/{session_id}"


def chat_payload(session_id: str, stream: bool = False, message: str = "hola") -> dict[str, Any]:
    """Builds a minimal chat request body."""
    return {"agent_id": "ecommerce", "session_id": session_id, "message": message, "stream": stream}


# ==============================================================================
# Fixtures: generous rate limits + a controllable fake dispatcher
# (global hit-counter isolation lives in `tests/conftest.py`)
# ==============================================================================

@pytest.fixture(autouse=True)
def _generous_rate_limits_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keeps both limits effectively unlimited by default; a test narrows one to
    actually exercise it, so unrelated tests in this file (e.g. the IDOR tests,
    which POST /chat as setup) never trip a limit they are not testing."""
    monkeypatch.setattr(settings, "RATE_LIMIT_CHAT_PER_MINUTE", 100_000)
    monkeypatch.setattr(settings, "RATE_LIMIT_CHAT_PER_MINUTE_PER_IP", 100_000)


class _FakeAgent:
    """Minimal stand-in for BaseAgent -- only the attributes chat_stream reads
    (`agent_id`, `name`) off the object `dispatch_stream` returns."""

    def __init__(self, agent_id: str = "ecommerce") -> None:
        self.agent_id = agent_id
        self.name = "Fake Agent"


async def _fake_token_generator() -> AsyncGenerator[str, None]:
    yield "hello "
    yield "world"


class CountingDispatcher:
    """Dispatcher double standing in for `get_agent_dispatcher()`.

    Answers every call successfully (no real LLM/network involved) while recording
    a real conversation turn into the SAME memory-service singleton the app itself
    uses (`get_memory_service()`) -- so the ownership regression tests below can
    assert against real, non-empty history without needing a real agent. Also
    counts calls, which is how the rate-limit tests prove a 429 short-circuits
    BEFORE any dispatcher/LLM work happens.
    """

    def __init__(self) -> None:
        self.dispatch_calls = 0
        self.dispatch_stream_calls = 0

    async def dispatch(self, request: ChatRequest) -> ChatResponse:
        self.dispatch_calls += 1
        await get_memory_service().add_message(
            session_id=request.session_id, role="user", content=request.message, agent_id=request.agent_id,
        )
        return ChatResponse(agent_id=request.agent_id, session_id=request.session_id, message="ok")

    async def dispatch_stream(self, request: ChatRequest, event_sink: Any = None) -> Any:
        self.dispatch_stream_calls += 1
        await get_memory_service().add_message(
            session_id=request.session_id, role="user", content=request.message, agent_id=request.agent_id,
        )
        return _FakeAgent(request.agent_id), _fake_token_generator()


def install_counting_dispatcher(monkeypatch: pytest.MonkeyPatch) -> CountingDispatcher:
    """Points the real chat router at a `CountingDispatcher` instance."""
    dispatcher = CountingDispatcher()
    monkeypatch.setattr(chat_module, "get_agent_dispatcher", lambda: dispatcher)
    return dispatcher


# ==============================================================================
# Rate limiting: blocks BEFORE the dispatcher/LLM is ever reached
# ==============================================================================

class TestChatRateLimiting:
    """Proves POST /chat and POST /chat/stream reject over-limit traffic with 429
    -- and, crucially, that the dispatcher (stand-in for the real cost: the LLM
    call) is never invoked for a request that gets 429."""

    def test_session_limit_returns_429_and_dispatcher_never_sees_the_blocked_requests(
        self, sync_client: TestClient, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(settings, "RATE_LIMIT_CHAT_PER_MINUTE", 3)
        dispatcher = install_counting_dispatcher(monkeypatch)

        statuses = [
            sync_client.post(CHAT_URL, json=chat_payload("sess_rl_chat")).status_code
            for _ in range(5)
        ]

        assert statuses == [200, 200, 200, 429, 429]
        # The two blocked requests incurred zero dispatcher (== zero LLM) calls.
        assert dispatcher.dispatch_calls == 3

    def test_stream_session_limit_returns_429_and_dispatcher_never_sees_the_blocked_requests(
        self, sync_client: TestClient, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(settings, "RATE_LIMIT_CHAT_PER_MINUTE", 2)
        dispatcher = install_counting_dispatcher(monkeypatch)

        statuses = [
            sync_client.post(STREAM_URL, json=chat_payload("sess_rl_stream", stream=True)).status_code
            for _ in range(4)
        ]

        assert statuses == [200, 200, 429, 429]
        assert dispatcher.dispatch_stream_calls == 2

    def test_per_ip_backstop_blocks_even_across_rotating_session_ids(
        self, sync_client: TestClient, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A scripted client rotating session_id per request must not bypass the
        per-session limit entirely -- the secondary per-IP limit still applies."""
        monkeypatch.setattr(settings, "RATE_LIMIT_CHAT_PER_MINUTE_PER_IP", 3)
        dispatcher = install_counting_dispatcher(monkeypatch)

        statuses = [
            sync_client.post(CHAT_URL, json=chat_payload(f"sess_rl_ip_{i}")).status_code
            for i in range(5)
        ]

        assert statuses == [200, 200, 200, 429, 429]
        assert dispatcher.dispatch_calls == 3

    def test_429_body_is_not_a_chat_response(
        self, sync_client: TestClient, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The 429 short-circuits before the handler body -- confirms the response
        shape is slowapi's own error JSON, never a (possibly stale/wrong) ChatResponse."""
        monkeypatch.setattr(settings, "RATE_LIMIT_CHAT_PER_MINUTE", 1)
        install_counting_dispatcher(monkeypatch)

        first = sync_client.post(CHAT_URL, json=chat_payload("sess_rl_shape"))
        assert first.status_code == 200
        blocked = sync_client.post(CHAT_URL, json=chat_payload("sess_rl_shape"))

        assert blocked.status_code == 429
        body = blocked.json()
        assert "message" not in body  # ChatResponse always has "message"; this doesn't
        assert "error" in body


# ==============================================================================
# History IDOR fix: GET/DELETE /chat/history/{session_id} require real ownership
# ==============================================================================

class TestHistoryOwnershipIDOR:
    """Proves GET/DELETE /chat/history/{session_id} require the exact ownership
    cookie minted for that session_id on first use, and that a real owner's own
    flow keeps working end-to-end."""

    def _create_session_and_capture_owner_cookie(
        self, sync_client: TestClient, monkeypatch: pytest.MonkeyPatch, session_id: str, message: str,
    ) -> str:
        install_counting_dispatcher(monkeypatch)
        response = sync_client.post(CHAT_URL, json=chat_payload(session_id, message=message))
        assert response.status_code == 200
        owner_cookie = response.cookies.get(OWNER_COOKIE_NAME)
        assert owner_cookie, "POST /chat must mint the ownership cookie on a session_id's first use"
        return owner_cookie

    def test_missing_cookie_returns_404_and_does_not_expose_history(
        self, sync_client: TestClient, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        session_id = "sess_idor_missing_cookie"
        self._create_session_and_capture_owner_cookie(
            sync_client, monkeypatch, session_id, message="my real secret order",
        )
        sync_client.cookies.clear()  # simulate a caller who presents no cookie at all

        response = sync_client.get(history_url(session_id))

        assert response.status_code == 404
        assert "my real secret order" not in response.text

    def test_wrong_cookie_returns_404_and_does_not_expose_or_delete_history(
        self, sync_client: TestClient, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        session_id = "sess_idor_wrong_cookie"
        real_owner_cookie = self._create_session_and_capture_owner_cookie(
            sync_client, monkeypatch, session_id, message="my real secret order",
        )
        sync_client.cookies.set(OWNER_COOKIE_NAME, "forged-token-an-attacker-guessed")

        get_response = sync_client.get(history_url(session_id))
        delete_response = sync_client.delete(history_url(session_id))

        assert get_response.status_code == 404
        assert "my real secret order" not in get_response.text
        assert delete_response.status_code == 404

        # Prove the forged-cookie DELETE above did not actually clear anything: the
        # real owner, replaying their genuine cookie, can still read the untouched
        # history afterward.
        sync_client.cookies.set(OWNER_COOKIE_NAME, real_owner_cookie)
        owner_recheck = sync_client.get(history_url(session_id))
        assert owner_recheck.status_code == 200
        assert owner_recheck.json()["total_messages"] >= 1

    def test_legitimate_owner_can_read_and_clear_their_own_history_end_to_end(
        self, sync_client: TestClient, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Regression: the IDOR fix must not break the real owner's own flow --
        create via POST /chat, capture the Set-Cookie the app itself returns,
        replay it to read, then clear."""
        session_id = "sess_idor_owner_flow"
        install_counting_dispatcher(monkeypatch)

        create_response = sync_client.post(
            CHAT_URL, json=chat_payload(session_id, message="please track my order"),
        )
        assert create_response.status_code == 200
        assert create_response.cookies.get(OWNER_COOKIE_NAME)

        read_response = sync_client.get(history_url(session_id))
        assert read_response.status_code == 200
        body = read_response.json()
        assert body["session_id"] == session_id
        assert body["total_messages"] >= 1
        assert any("please track my order" in item["content"] for item in body["messages"])

        clear_response = sync_client.delete(history_url(session_id))
        assert clear_response.status_code == 200
        assert clear_response.json()["status"] == "ok"

        # clear_history also clears the ownership record (spec requirement), so the
        # session_id is now indistinguishable from one that was never used at all --
        # even the true owner's still-valid-looking cookie no longer matches anything.
        after_clear = sync_client.get(history_url(session_id))
        assert after_clear.status_code == 404

    def test_second_post_to_an_already_owned_session_does_not_reissue_a_cookie(
        self, sync_client: TestClient, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Ownership is minted once, on first use -- not re-minted every turn."""
        session_id = "sess_idor_no_remint"
        install_counting_dispatcher(monkeypatch)

        first = sync_client.post(CHAT_URL, json=chat_payload(session_id, message="turn one"))
        assert first.cookies.get(OWNER_COOKIE_NAME)

        second = sync_client.post(CHAT_URL, json=chat_payload(session_id, message="turn two"))
        assert OWNER_COOKIE_NAME not in second.cookies

    def test_cross_session_cookie_returns_404(
        self, sync_client: TestClient, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A valid ownership cookie for session A must not read or delete session B."""
        cookie_a = self._create_session_and_capture_owner_cookie(
            sync_client, monkeypatch, "sess_idor_cross_a", "secret A",
        )
        self._create_session_and_capture_owner_cookie(
            sync_client, monkeypatch, "sess_idor_cross_b", "secret B",
        )

        sync_client.cookies.clear()
        sync_client.cookies.set(OWNER_COOKIE_NAME, cookie_a)
        assert sync_client.get(history_url("sess_idor_cross_b")).status_code == 404
        assert sync_client.delete(history_url("sess_idor_cross_b")).status_code == 404

    def test_delete_without_cookie_returns_404(
        self, sync_client: TestClient, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """DELETE /history without an ownership cookie returns 404 without deleting."""
        session_id = "sess_idor_del_nocookie"
        self._create_session_and_capture_owner_cookie(
            sync_client, monkeypatch, session_id, "keep me",
        )

        sync_client.cookies.clear()
        assert sync_client.delete(history_url(session_id)).status_code == 404


# ==============================================================================
# Unit tests: session_or_ip_key & cookie flags
# ==============================================================================

class TestSessionOrIpKey:
    """Direct unit tests for app.core.rate_limit.session_or_ip_key."""

    @staticmethod
    def _make_request(body: bytes | None, host: str = "10.0.0.1") -> Any:
        from types import SimpleNamespace

        return SimpleNamespace(_body=body, client=SimpleNamespace(host=host))

    def test_extracts_and_strips_valid_session_id(self) -> None:
        from app.core.rate_limit import session_or_ip_key

        req = self._make_request(b'{"session_id": "  sess_1  ", "message": "hola"}')
        assert session_or_ip_key(req) == "session:sess_1"

    @pytest.mark.parametrize(
        "body",
        [
            b'{"session_id": "   "}',
            b'{"session_id": ""}',
            b"{bad json",
            b"[1, 2, 3]",
            None,
        ],
        ids=["whitespace-session", "empty-session", "malformed-json", "non-dict-json", "none-body"],
    )
    def test_falls_back_to_ip_without_raising(self, body: bytes | None) -> None:
        from app.core.rate_limit import session_or_ip_key

        req = self._make_request(body, host="10.0.0.9")
        assert session_or_ip_key(req) == "ip:10.0.0.9"


class TestOwnerCookieFlags:
    """Verifies HttpOnly, Secure, and SameSite pairing per environment."""

    @pytest.mark.parametrize("env", ["development", "testing"])
    def test_local_environments_use_lax_and_insecure_cookie(
        self, monkeypatch: pytest.MonkeyPatch, env: str,
    ) -> None:
        monkeypatch.setattr(settings, "ENVIRONMENT", env)
        assert chat_module._owner_cookie_kwargs() == {
            "httponly": True,
            "secure": False,
            "samesite": "lax",
        }

    @pytest.mark.parametrize("env", ["production", "staging"])
    def test_deployed_environments_use_secure_and_none_samesite(
        self, monkeypatch: pytest.MonkeyPatch, env: str,
    ) -> None:
        monkeypatch.setattr(settings, "ENVIRONMENT", env)
        assert chat_module._owner_cookie_kwargs() == {
            "httponly": True,
            "secure": True,
            "samesite": "none",
        }


# ==============================================================================
# Per-Account Session Isolation (Analytics & E-Commerce)
# ==============================================================================

class TestPerAccountSessionIsolation:
    """Verifies that two accounts reusing the same session_id NEVER share history."""

    def test_scope_session_id_separates_users_and_blocks_anonymous_prefix_spoof(self) -> None:
        from app.services.memory import scope_session_id

        assert scope_session_id("sess_shared", user_id=10) == "u:10:sess_shared"
        assert scope_session_id("sess_shared", user_id=20) == "u:20:sess_shared"
        assert scope_session_id("sess_shared", user_id=None) == "sess_shared"
        # An anonymous caller passing a raw "u:10:..." session_id must NEVER collide
        # with authenticated user 10's scoped key.
        spoofed = scope_session_id("u:10:sess_shared", user_id=None)
        assert spoofed != scope_session_id("sess_shared", user_id=10)
        assert spoofed.startswith("anon:")

    def test_two_authenticated_ecommerce_accounts_with_same_session_id_have_isolated_history(
        self,
        sync_client: TestClient,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Account A and Account B sending the exact same session_id to /chat must
        get independent Redis/memory history and isolated /history/{session_id} access."""
        from app.services.django_api import get_django_api_service

        django = get_django_api_service()

        async def _fake_validate_token(token: str) -> dict[str, Any]:
            if token == "token-user-a":
                return {"valid": True, "user_id": 101, "username": "alice", "is_staff": False, "is_superuser": False, "error": None}
            if token == "token-user-b":
                return {"valid": True, "user_id": 202, "username": "bob", "is_staff": False, "is_superuser": False, "error": None}
            return {"valid": False, "user_id": None, "username": None, "is_staff": False, "is_superuser": False, "error": "invalid"}

        monkeypatch.setattr(django, "validate_user_token", _fake_validate_token)

        seen_histories: list[list[str]] = []

        class _RecordingDispatcher:
            async def dispatch(self, req: Any) -> ChatResponse:
                from app.services.memory import get_memory_service, get_session_user_id, scope_session_id

                mem = get_memory_service()
                scoped = scope_session_id(req.session_id, get_session_user_id())
                prev = await mem.get_history(scoped, limit=20)
                seen_histories.append([m["content"] for m in prev])
                await mem.add_message(scoped, role="user", content=req.message, agent_id=req.agent_id)
                await mem.add_message(scoped, role="model", content=f"reply:{req.message}", agent_id=req.agent_id)
                return ChatResponse(agent_id=req.agent_id, session_id=req.session_id, message=f"reply:{req.message}", metadata={})

        monkeypatch.setattr(chat_module, "get_agent_dispatcher", lambda: _RecordingDispatcher())

        shared_sid = "sess_shared_browser_1"

        # 1. Alice sends a message -> receives Alice's ownership cookie
        r_a1 = sync_client.post(
            CHAT_URL,
            json={"agent_id": "ecommerce", "session_id": shared_sid, "message": "Alice secret cart", "user_token": "token-user-a"},
        )
        assert r_a1.status_code == 200
        assert seen_histories[-1] == []
        alice_cookie = r_a1.cookies.get(OWNER_COOKIE_NAME)
        assert alice_cookie

        # 2. Bob logs in on the SAME browser (same session_id) -> sees EMPTY history, NOT Alice's
        r_b1 = sync_client.post(
            CHAT_URL,
            json={"agent_id": "ecommerce", "session_id": shared_sid, "message": "Bob headphones", "user_token": "token-user-b"},
        )
        assert r_b1.status_code == 200
        assert seen_histories[-1] == []
        bob_cookie = r_b1.cookies.get(OWNER_COOKIE_NAME)
        assert bob_cookie and bob_cookie != alice_cookie

        # 3. Bob's history endpoint with Bob's Bearer token returns ONLY Bob's messages
        h_b = sync_client.get(
            history_url(shared_sid),
            headers={"Authorization": "Bearer token-user-b"},
        )
        assert h_b.status_code == 200
        bob_contents = [m["content"] for m in h_b.json()["messages"]]
        assert "Bob headphones" in bob_contents
        assert "Alice secret cart" not in bob_contents

        # 4. Bob presenting Alice's cookie with Bob's Bearer token cannot read or delete Alice's history (404)
        sync_client.cookies.set(OWNER_COOKIE_NAME, alice_cookie)
        h_cross = sync_client.get(
            history_url(shared_sid),
            headers={"Authorization": "Bearer token-user-b"},
        )
        assert h_cross.status_code == 404
        d_cross = sync_client.delete(
            history_url(shared_sid),
            headers={"Authorization": "Bearer token-user-b"},
        )
        assert d_cross.status_code == 404

        # 5. Anonymous call with Alice's cookie cannot read Alice's authenticated history (404)
        h_anon = sync_client.get(history_url(shared_sid))
        assert h_anon.status_code == 404

        # 6. Alice with Alice's cookie + Alice's Bearer token reads ONLY Alice's history
        h_a = sync_client.get(
            history_url(shared_sid),
            headers={"Authorization": "Bearer token-user-a"},
        )
        assert h_a.status_code == 200
        alice_contents = [m["content"] for m in h_a.json()["messages"]]
        assert "Alice secret cart" in alice_contents
        assert "Bob headphones" not in alice_contents

    def test_portfolio_agent_does_not_call_django_token_validation(
        self,
        sync_client: TestClient,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """PortfolioAgent must stay 100% independent of Django even if a user_token is present."""
        from app.services.django_api import get_django_api_service

        django = get_django_api_service()

        async def _must_not_be_called(token: str) -> dict[str, Any]:
            raise AssertionError("Portfolio chat must not validate user_token against Django")

        monkeypatch.setattr(django, "validate_user_token", _must_not_be_called)

        class _StubDispatcher:
            async def dispatch(self, req: Any) -> ChatResponse:
                return ChatResponse(agent_id="portfolio", session_id=req.session_id, message="Hi", metadata={})

        monkeypatch.setattr(chat_module, "get_agent_dispatcher", lambda: _StubDispatcher())

        res = sync_client.post(
            CHAT_URL,
            json={"agent_id": "portfolio", "session_id": "sess_port_1", "message": "Hello", "user_token": "some-jwt"},
        )
        assert res.status_code == 200
