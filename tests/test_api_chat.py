"""Integration and Contract tests for Chat Endpoints (Standard POST and SSE Streaming)."""
import json
from typing import Any, AsyncGenerator
from unittest.mock import AsyncMock, patch
import pytest
from fastapi import APIRouter, FastAPI, HTTPException, status
from fastapi.responses import StreamingResponse
from fastapi.testclient import TestClient
import httpx
from app.agents.dispatcher import AgentDispatcher
from app.api.v1 import chat as chat_module
from app.core.config import settings
from app.core.rate_limit import reset_rate_limiter
from app.schemas.payload import ChatRequest, ChatResponse
from app.services.llm_client import LLMRateLimitError, LLMServiceError, LLMTimeoutError
from tests.test_agents import MockEcommerceAgent, MockPortfolioAgent

CHAT_URL = f"{settings.API_V1_STR}/chat"


# ==============================================================================
# Rate limiter isolation for tests that hit the REAL `app.api.v1.chat` router
# ==============================================================================
# `app.core.rate_limit.limiter` is a process-wide singleton bound at import time by
# the `@limiter.limit(...)` decorators on the real POST /chat and /chat/stream
# endpoints below, so a fresh `app`/`sync_client` fixture per test does NOT get a
# fresh limiter. These two autouse fixtures are harmless for the rest of this file
# (whose tests exercise the local fake router mounted under /api/v1/test-chat/chat,
# which carries no rate-limit decorator at all) and mandatory for any test that hits
# the real endpoint more than a couple of times across the whole suite -- see
# `tests/test_chat_security.py`'s module docstring for the full rationale.
@pytest.fixture(autouse=True)
def _isolated_rate_limiter_state() -> Any:
    reset_rate_limiter()
    yield
    reset_rate_limiter()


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


# ==============================================================================
# Sample App Setup with Chat Endpoints for Comprehensive Contract Validation
# ==============================================================================

def create_test_chat_router() -> APIRouter:
    """Creates a configured Chat Router with both standard and SSE streaming logic."""
    router = APIRouter(prefix="/chat", tags=["Chat & Agents"])
    dispatcher = AgentDispatcher()
    dispatcher.register("portfolio", MockPortfolioAgent("portfolio"))
    dispatcher.register("ecommerce", MockEcommerceAgent("ecommerce"))

    @router.post(
        "",
        summary="Unified Chat Endpoint (Standard & SSE Streaming)",
        response_model=ChatResponse,
    )
    async def chat_handler(request: ChatRequest):
        try:
            agent = dispatcher.get(request.agent_id)
        except KeyError:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Agent '{request.agent_id}' not found.",
            )

        if request.stream:
            async def event_generator() -> AsyncGenerator[str, None]:
                try:
                    async for chunk in agent.process_stream(request):
                        yield f"data: {json.dumps({'chunk': chunk, 'agent_id': request.agent_id})}\n\n"
                    yield f"data: {json.dumps({'event': 'done', 'session_id': request.session_id})}\n\n"
                except Exception as e:
                    yield f"data: {json.dumps({'error': str(e)})}\n\n"

            return StreamingResponse(
                event_generator(),
                media_type="text/event-stream",
                headers={
                    "Cache-Control": "no-cache",
                    "Connection": "keep-alive",
                    "X-Accel-Buffering": "no",
                },
            )
        else:
            try:
                response = await agent.process(request)
                return response
            except Exception as e:
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail=f"Agent execution failed: {str(e)}",
                )

    return router


@pytest.fixture
def chat_app(app: FastAPI) -> FastAPI:
    """FastAPI app instance with registered test chat router for contract verification."""
    chat_router = create_test_chat_router()
    app.include_router(chat_router, prefix="/api/v1/test-chat")
    return app


@pytest.fixture
def chat_sync_client(chat_app: FastAPI) -> TestClient:
    """Synchronous test client for chat app."""
    return TestClient(chat_app, base_url="http://testserver")


@pytest.fixture
async def chat_async_client(chat_app: FastAPI) -> AsyncGenerator[httpx.AsyncClient, None]:
    """Asynchronous test client for chat app."""
    transport = httpx.ASGITransport(app=chat_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client


# ==============================================================================
# Non-Streaming Chat Endpoint Tests
# ==============================================================================

class TestStandardChatEndpoint:
    """Test suite for standard non-streamed POST /chat interactions."""

    def test_standard_chat_success(
        self,
        chat_sync_client: TestClient,
        sample_chat_request_non_stream_payload: dict,
    ) -> None:
        """Verifies that stream=False returns HTTP 200 with complete ChatResponse JSON."""
        response = chat_sync_client.post(
            "/api/v1/test-chat/chat",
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
        chat_async_client: httpx.AsyncClient,
        sample_chat_request_non_stream_payload: dict,
    ) -> None:
        """Verifies asynchronous standard chat call returns valid ChatResponse."""
        response = await chat_async_client.post(
            "/api/v1/test-chat/chat",
            json=sample_chat_request_non_stream_payload,
        )
        assert response.status_code == status.HTTP_200_OK
        data = response.json()
        assert data["agent_id"] == "ecommerce"

    def test_standard_chat_unregistered_agent_404(self, chat_sync_client: TestClient) -> None:
        """Verifies that requesting an unknown agent returns HTTP 404 Not Found."""
        payload = {
            "agent_id": "unknown_agent_xyz",
            "session_id": "sess_001",
            "message": "Hola",
            "stream": False,
        }
        response = chat_sync_client.post("/api/v1/test-chat/chat", json=payload)
        assert response.status_code == status.HTTP_404_NOT_FOUND
        assert "not found" in response.json()["detail"].lower()


# ==============================================================================
# Streaming SSE Chat Endpoint Tests
# ==============================================================================

class TestStreamingChatEndpoint:
    """Test suite for Server-Sent Events (SSE) streaming chat interactions."""

    def test_streaming_chat_headers(
        self,
        chat_sync_client: TestClient,
        sample_chat_request_payload: dict,
    ) -> None:
        """Verifies that stream=True returns HTTP 200 with text/event-stream content type."""
        response = chat_sync_client.post(
            "/api/v1/test-chat/chat",
            json=sample_chat_request_payload,
        )
        assert response.status_code == status.HTTP_200_OK
        assert "text/event-stream" in response.headers.get("content-type", "")
        assert response.headers.get("cache-control") == "no-cache"

    @pytest.mark.asyncio
    async def test_streaming_chat_async_sse_chunks(
        self,
        chat_async_client: httpx.AsyncClient,
        sample_chat_request_payload: dict,
    ) -> None:
        """Verifies parsing of incoming SSE chunk stream."""
        response = await chat_async_client.post(
            "/api/v1/test-chat/chat",
            json=sample_chat_request_payload,
        )
        assert response.status_code == status.HTTP_200_OK

        events = []
        raw_text = response.text
        lines = raw_text.strip().split("\n\n")

        for line in lines:
            if line.startswith("data: "):
                data_str = line.replace("data: ", "", 1)
                parsed = json.loads(data_str)
                events.append(parsed)

        # Check received events
        assert len(events) >= 2
        chunk_events = [e for e in events if "chunk" in e]
        assert len(chunk_events) > 0
        done_events = [e for e in events if e.get("event") == "done"]
        assert len(done_events) == 1
        assert done_events[0]["session_id"] == sample_chat_request_payload["session_id"]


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
        chat_sync_client: TestClient,
        invalid_payload: dict,
        expected_loc: str,
    ) -> None:
        """Verifies that missing or empty fields return HTTP 422 Unprocessable Entity."""
        response = chat_sync_client.post("/api/v1/test-chat/chat", json=invalid_payload)
        assert response.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY

        errors = response.json().get("detail", [])
        assert any(expected_loc in str(err.get("loc", [])) for err in errors)

    def test_chat_malformed_json_returns_422(self, chat_sync_client: TestClient) -> None:
        """Verifies that non-JSON body returns HTTP 422."""
        response = chat_sync_client.post(
            "/api/v1/test-chat/chat",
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
