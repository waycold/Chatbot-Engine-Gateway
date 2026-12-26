"""Integration and Contract tests for Chat Endpoints (Standard POST and SSE Streaming)."""
import json
from typing import Any
import pytest
from fastapi import status
from fastapi.testclient import TestClient
import httpx
from app.agents.dispatcher import AgentDispatcher
from app.api.v1 import chat as chat_module
from app.core.config import settings
from app.services.llm_client import LLMRateLimitError, LLMServiceError, LLMTimeoutError
from tests.test_agents import MockEcommerceAgent, MockPortfolioAgent

CHAT_URL = f"{settings.API_V1_STR}/chat"
STREAM_URL = f"{settings.API_V1_STR}/chat/stream"


# ==============================================================================
# Rate limiter isolation for tests that hit the REAL `app.api.v1.chat` router
# ==============================================================================
# These autouse fixtures keep the shared limiter generous for tests that hit the
# real `app.api.v1.chat` router (global hit-counter isolation lives in `conftest.py`).
@pytest.fixture(autouse=True)
def _generous_rate_limits_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "RATE_LIMIT_CHAT_PER_MINUTE", 100_000)
    monkeypatch.setattr(settings, "RATE_LIMIT_CHAT_PER_MINUTE_PER_IP", 100_000)


class _ErroringDispatcher:
    """Dispatcher double whose `dispatch`/`dispatch_stream` raise a canned exception.

    Used to prove the REAL `app.api.v1.chat` router's own exception-to-status
    mapping (lines ~111-141 of that module) actually maps genuine
    `LLMRateLimitError` / `LLMTimeoutError` / `LLMServiceError` instances to the
    correct HTTP status codes -- as opposed to a fake router that raises the target
    `HTTPException` itself, which would exercise nothing but the test's own setup.
    """

    def __init__(self, error: Exception) -> None:
        self._error = error

    async def dispatch(self, request: Any) -> Any:
        raise self._error

    async def dispatch_stream(self, request: Any, event_sink: Any = None) -> Any:
        raise self._error


def install_erroring_dispatcher(monkeypatch: pytest.MonkeyPatch, error: Exception) -> None:
    """Points the real chat router at a dispatcher that always raises `error`."""
    monkeypatch.setattr(chat_module, "get_agent_dispatcher", lambda: _ErroringDispatcher(error))


def _install_mock_dispatcher(monkeypatch: pytest.MonkeyPatch) -> None:
    """Points the real chat router at a dispatcher backed by lightweight mock agents."""
    dispatcher = AgentDispatcher()
    dispatcher.register("portfolio", MockPortfolioAgent("portfolio"))
    dispatcher.register("ecommerce", MockEcommerceAgent("ecommerce"))
    monkeypatch.setattr(chat_module, "get_agent_dispatcher", lambda: dispatcher)


# ==============================================================================
# Non-Streaming Chat Endpoint Tests
# ==============================================================================

class TestStandardChatEndpoint:
    """Test suite for standard non-streamed POST /api/v1/chat interactions."""

    def test_standard_chat_success(
        self,
        sync_client: TestClient,
        monkeypatch: pytest.MonkeyPatch,
        sample_chat_request_non_stream_payload: dict,
    ) -> None:
        """Verifies that POST /api/v1/chat returns HTTP 200 with complete ChatResponse JSON."""
        _install_mock_dispatcher(monkeypatch)
        response = sync_client.post(
            CHAT_URL,
            json=sample_chat_request_non_stream_payload,
        )
        assert response.status_code == status.HTTP_200_OK

        data = response.json()
        assert data["agent_id"] == "ecommerce"
        assert data["session_id"] == sample_chat_request_non_stream_payload["session_id"]
        assert "[Ecommerce]" in data["message"]
        assert "metadata" in data

    @pytest.mark.asyncio
    async def test_standard_chat_async_success(
        self,
        async_client: httpx.AsyncClient,
        monkeypatch: pytest.MonkeyPatch,
        sample_chat_request_non_stream_payload: dict,
    ) -> None:
        """Verifies asynchronous standard chat call returns valid ChatResponse."""
        _install_mock_dispatcher(monkeypatch)
        response = await async_client.post(
            CHAT_URL,
            json=sample_chat_request_non_stream_payload,
        )
        assert response.status_code == status.HTTP_200_OK
        data = response.json()
        assert data["agent_id"] == "ecommerce"
        assert data["session_id"] == sample_chat_request_non_stream_payload["session_id"]
        assert "[Ecommerce]" in data["message"]

    def test_standard_chat_key_error_returns_404(
        self,
        sync_client: TestClient,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Verifies the real router maps KeyError from dispatcher to HTTP 404 Not Found."""
        install_erroring_dispatcher(monkeypatch, KeyError("unknown_agent_xyz"))
        payload = {
            "agent_id": "unknown_agent_xyz",
            "session_id": "sess_001",
            "message": "Hola",
            "stream": False,
        }
        response = sync_client.post(CHAT_URL, json=payload)
        assert response.status_code == status.HTTP_404_NOT_FOUND
        assert "unknown_agent_xyz" in response.json()["detail"]


# ==============================================================================
# Streaming SSE Chat Endpoint Tests
# ==============================================================================

class TestStreamingChatEndpoint:
    """Test suite for Server-Sent Events (SSE) streaming POST /api/v1/chat/stream interactions."""

    def test_streaming_chat_headers(
        self,
        sync_client: TestClient,
        monkeypatch: pytest.MonkeyPatch,
        sample_chat_request_payload: dict,
    ) -> None:
        """Verifies that POST /api/v1/chat/stream returns HTTP 200 with real SSE headers."""
        _install_mock_dispatcher(monkeypatch)
        response = sync_client.post(
            STREAM_URL,
            json=sample_chat_request_payload,
        )
        assert response.status_code == status.HTTP_200_OK
        assert "text/event-stream" in response.headers.get("content-type", "")
        assert response.headers.get("cache-control") == "no-cache, no-transform"
        assert response.headers.get("x-accel-buffering") == "no"

    @pytest.mark.asyncio
    async def test_streaming_chat_async_sse_chunks(
        self,
        async_client: httpx.AsyncClient,
        monkeypatch: pytest.MonkeyPatch,
        sample_chat_request_payload: dict,
    ) -> None:
        """Verifies parsing of incoming SSE StreamTokenChunk stream and [DONE] sentinel."""
        _install_mock_dispatcher(monkeypatch)
        response = await async_client.post(
            STREAM_URL,
            json=sample_chat_request_payload,
        )
        assert response.status_code == status.HTTP_200_OK

        data_lines = [
            block.removeprefix("data: ")
            for block in response.text.strip().split("\n\n")
            if block.startswith("data: ")
        ]
        assert data_lines, "Expected at least one SSE data frame"
        assert data_lines[-1] == "[DONE]"

        events = [json.loads(line) for line in data_lines[:-1]]
        token_events = [e for e in events if e.get("done") is False]
        assert token_events
        assert all(isinstance(e.get("token"), str) and e["token"] for e in token_events)

        done_events = [e for e in events if e.get("done") is True]
        assert len(done_events) == 1
        assert done_events[0]["session_id"] == sample_chat_request_payload["session_id"]
        assert "metadata" in done_events[0]

    @pytest.mark.parametrize(
        "exc,expected_status",
        [
            (LLMRateLimitError("quota hit"), 429),
            (LLMTimeoutError("stream timed out"), 504),
        ],
        ids=["rate-limit-429", "timeout-504"],
    )
    def test_streaming_chat_mid_stream_error_events(
        self,
        sync_client: TestClient,
        monkeypatch: pytest.MonkeyPatch,
        sample_chat_request_payload: dict,
        exc: Exception,
        expected_status: int,
    ) -> None:
        """Verifies mid-stream 429/504 errors are emitted as structured SSE error events."""

        class _MidStreamFailDispatcher:
            async def dispatch_stream(self, request: Any, event_sink: Any = None) -> Any:
                agent = MockEcommerceAgent("ecommerce")

                async def _failing_gen():
                    yield "partial "
                    raise exc

                return agent, _failing_gen()

        monkeypatch.setattr(chat_module, "get_agent_dispatcher", lambda: _MidStreamFailDispatcher())
        response = sync_client.post(STREAM_URL, json=sample_chat_request_payload)
        assert response.status_code == status.HTTP_200_OK

        error_blocks = [
            block for block in response.text.strip().split("\n\n")
            if block.startswith("event: error\n")
        ]
        assert len(error_blocks) == 1
        data_line = error_blocks[0].split("data: ", 1)[1]
        payload = json.loads(data_line)
        assert payload["status_code"] == expected_status
        assert payload["done"] is True


class TestListAgentsEndpoint:
    """Covers GET /api/v1/chat/agents."""

    def test_list_registered_agents_endpoint(
        self, sync_client: TestClient, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _install_mock_dispatcher(monkeypatch)
        response = sync_client.get(f"{settings.API_V1_STR}/chat/agents")
        assert response.status_code == status.HTTP_200_OK
        body = response.json()
        assert body["agents"]
        for agent in body["agents"]:
            assert agent["agent_id"]
            assert agent["name"]
            assert "description" in agent


# ==============================================================================
# Payload Validation & Error Handling Tests (422, 500, Rate Limit)
# ==============================================================================

class TestChatValidationAndErrors:
    """Test suite for input validation, malformed payloads, and server errors."""

    @pytest.mark.parametrize(
        "invalid_payload,expected_loc",
        [
            ({"session_id": "s1", "message": "m1"}, "agent_id"),
            ({"agent_id": "portfolio", "message": "m1"}, "session_id"),
            ({"agent_id": "portfolio", "session_id": "s1"}, "message"),
            ({"agent_id": "", "session_id": "s1", "message": "m1"}, "agent_id"),
            ({"agent_id": "portfolio", "session_id": "", "message": "m1"}, "session_id"),
            ({"agent_id": "portfolio", "session_id": "s1", "message": ""}, "message"),
        ],
    )
    def test_chat_invalid_payload_returns_422(
        self,
        sync_client: TestClient,
        invalid_payload: dict,
        expected_loc: str,
    ) -> None:
        """Verifies that missing or empty fields return HTTP 422 Unprocessable Entity."""
        response = sync_client.post(CHAT_URL, json=invalid_payload)
        assert response.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY

        errors = response.json().get("detail", [])
        assert any(expected_loc in err.get("loc", []) for err in errors)

    def test_chat_malformed_json_returns_422(self, sync_client: TestClient) -> None:
        """Verifies that non-JSON body returns HTTP 422."""
        response = sync_client.post(
            CHAT_URL,
            content="invalid-plain-text-body",
            headers={"Content-Type": "application/json"},
        )
        assert response.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY

    def test_chat_agent_execution_error_500(
        self, sync_client: TestClient, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Verifies the REAL `chat_completion` endpoint maps `LLMServiceError` to HTTP 500.

        Exercises `app.api.v1.chat`'s own except-clause wiring via a dispatcher
        double that raises a genuine `LLMServiceError` -- unlike a fake router that
        raises the target `HTTPException` itself, which would exercise nothing but
        the test's own setup and could not catch a broken/removed mapping in the
        real router.
        """
        install_erroring_dispatcher(
            monkeypatch, LLMServiceError("Agent processing internal failure: Out of memory"),
        )

        response = sync_client.post(
            CHAT_URL,
            json={"agent_id": "portfolio", "session_id": "s1", "message": "test"},
        )

        assert response.status_code == status.HTTP_500_INTERNAL_SERVER_ERROR
        assert response.json()["detail"] == "Agent processing internal failure: Out of memory"

    def test_chat_rate_limit_error_429(
        self, sync_client: TestClient, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Verifies the REAL `chat_completion` endpoint maps `LLMRateLimitError` to HTTP 429."""
        install_erroring_dispatcher(
            monkeypatch, LLMRateLimitError("Google GenAI Quota Exceeded (429 Resource Exhausted)"),
        )

        response = sync_client.post(
            CHAT_URL,
            json={"agent_id": "portfolio", "session_id": "s1", "message": "test"},
        )

        assert response.status_code == status.HTTP_429_TOO_MANY_REQUESTS
        assert "Quota Exceeded" in response.json()["detail"]

    def test_chat_timeout_error_504(
        self, sync_client: TestClient, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Verifies the REAL `chat_completion` endpoint maps `LLMTimeoutError` to HTTP 504.

        The pre-existing pair of tests this file replaced never exercised this
        branch (`except LLMTimeoutError` in `app/api/v1/chat.py`) at all.
        """
        install_erroring_dispatcher(monkeypatch, LLMTimeoutError("LLM generation timed out."))

        response = sync_client.post(
            CHAT_URL,
            json={"agent_id": "portfolio", "session_id": "s1", "message": "test"},
        )

        assert response.status_code == status.HTTP_504_GATEWAY_TIMEOUT
        assert response.json()["detail"] == "LLM generation timed out."


class TestStrictAgentIdAndMessageValidation:
    """Covers HTTP 422 (missing/blank agent_id, >4000 char message) and HTTP 404 (unregistered agent_id)."""

    @pytest.mark.parametrize("endpoint", [CHAT_URL, STREAM_URL])
    @pytest.mark.parametrize(
        "payload",
        [
            {"session_id": "s_val", "message": "hello"},
            {"agent_id": "", "session_id": "s_val", "message": "hello"},
            {"agent_id": "   ", "session_id": "s_val", "message": "hello"},
            {"agent_id": "ecommerce", "session_id": "s_val", "message": "x" * 4001},
        ],
        ids=["missing_agent_id", "empty_agent_id", "blank_agent_id", "message_too_long"],
    )
    def test_invalid_agent_id_or_oversized_message_returns_422(
        self,
        sync_client: TestClient,
        monkeypatch: pytest.MonkeyPatch,
        endpoint: str,
        payload: dict[str, Any],
    ) -> None:
        _install_mock_dispatcher(monkeypatch)
        response = sync_client.post(endpoint, json=payload)
        assert response.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY

    @pytest.mark.parametrize("endpoint", [CHAT_URL, STREAM_URL])
    @pytest.mark.parametrize("bad_agent_id", ["auto", "default", "general", "unknown"])
    def test_unregistered_agent_id_returns_404(
        self,
        sync_client: TestClient,
        monkeypatch: pytest.MonkeyPatch,
        endpoint: str,
        bad_agent_id: str,
    ) -> None:
        _install_mock_dispatcher(monkeypatch)
        response = sync_client.post(
            endpoint,
            json={"agent_id": bad_agent_id, "session_id": "s_404", "message": "hello"},
        )
        assert response.status_code == status.HTTP_404_NOT_FOUND
