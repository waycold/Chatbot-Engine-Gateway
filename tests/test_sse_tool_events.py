"""Contract tests for the SSE stream after tool-progress multiplexing.

Requires FastAPI, so this suite only runs in the project venv.

`/api/v1/chat/stream` gained `event: tool_start` / `event: tool_end` frames, pushed
through the same `asyncio.Queue` as the token frames. Two things are asserted, and the
second matters more than the first:

  1. the new frames appear, are valid JSON, and are correctly ordered; and
  2. the PRE-EXISTING contract is byte-for-byte unchanged — anonymous `data: {...}`
     token frames, the final `done: true` chunk, and the trailing `data: [DONE]`.

The frontend's SSE reader was written against that original contract. An extra named
event is additive and safe for a compliant reader, but reordering, renaming, or
dropping the `[DONE]` sentinel would leave the widget spinning forever with a fully
successful HTTP 200 in the logs.
"""
import json
from typing import Any, AsyncGenerator, Optional
import pytest
from fastapi.testclient import TestClient

from app.agents.base import BaseAgent, EventSink
from app.agents.dispatcher import AgentDispatcher
from app.api.v1 import chat as chat_module
from app.core.config import settings
from app.schemas.payload import ChatRequest, ChatResponse

STREAM_URL = f"{settings.API_V1_STR}/chat/stream"


# ==============================================================================
# A scripted agent that emits a two-tool chain plus tokens
# ==============================================================================

class ToolChainAgent(BaseAgent):
    """Agent double that emits a realistic chained-tool stream through the event sink.

    Its `process_stream` accepts `event_sink` as a keyword-only argument, which is what
    `AgentDispatcher._accepts_event_sink` inspects before forwarding the sink.
    """

    def __init__(self, agent_id: str = "ecommerce", fail_midway: bool = False) -> None:
        super().__init__(agent_id=agent_id, name="Tool Chain Test Agent")
        self.fail_midway = fail_midway

    async def process(self, request: ChatRequest) -> ChatResponse:
        """Unused by the streaming tests, but required by the abstract base."""
        return ChatResponse(agent_id=self.agent_id, session_id=request.session_id, message="ok")

    async def process_stream(
        self,
        request: ChatRequest,
        *,
        event_sink: Optional[EventSink] = None,
    ) -> AsyncGenerator[str, None]:
        """Emits two full tool cycles, then three answer tokens."""
        for tool_name, label in (
            ("semantic_catalog_search", "Searching the catalog..."),
            ("check_stock_and_price", "Checking stock and price..."),
        ):
            if event_sink is not None:
                await event_sink("tool_start", {"tool": tool_name, "label": label})
                await event_sink("tool_end", {"tool": tool_name, "ok": True})

        if self.fail_midway:
            raise RuntimeError("the model provider failed mid-stream")

        for token in ("The FastAPI ", "course ", "is available."):
            yield token


class ToollessAgent(BaseAgent):
    """Agent double with the legacy single-argument `process_stream` signature.

    Agents outside this refactor (and older test doubles) still define
    `process_stream(self, request)`. Passing them an unexpected keyword would raise a
    TypeError, so the dispatcher must detect the signature and call the legacy form.
    """

    def __init__(self, agent_id: str = "portfolio") -> None:
        super().__init__(agent_id=agent_id, name="Legacy Signature Agent")

    async def process(self, request: ChatRequest) -> ChatResponse:
        """Unused by the streaming tests."""
        return ChatResponse(agent_id=self.agent_id, session_id=request.session_id, message="ok")

    async def process_stream(self, request: ChatRequest) -> AsyncGenerator[str, None]:
        """Yields plain tokens with no progress events at all."""
        for token in ("Hello ", "I am ", "the portfolio."):
            yield token


def install_dispatcher(monkeypatch: pytest.MonkeyPatch, agent: BaseAgent) -> AgentDispatcher:
    """Points the chat router at a dispatcher containing only the given agent."""
    dispatcher = AgentDispatcher()
    dispatcher.register(agent.agent_id, agent)
    monkeypatch.setattr(chat_module, "get_agent_dispatcher", lambda: dispatcher)
    return dispatcher


def payload(agent_id: str = "ecommerce", message: str = "do you have the FastAPI course?") -> dict[str, Any]:
    """Builds a streaming chat request payload."""
    return {"agent_id": agent_id, "session_id": "sess_sse_qa", "message": message, "stream": True}


# ==============================================================================
# SSE frame parsing
# ==============================================================================

def parse_sse(raw: str) -> list[dict[str, Any]]:
    """Parses a raw SSE body into ordered `{"event", "data"}` frames.

    Written by hand rather than with an SSE library so the test asserts on the exact
    bytes the browser receives, including the anonymous-event default.
    """
    frames: list[dict[str, Any]] = []
    for block in raw.split("\n\n"):
        block = block.strip("\n")
        if not block:
            continue
        event_name: Optional[str] = None
        data_lines: list[str] = []
        for line in block.split("\n"):
            if line.startswith("event:"):
                event_name = line[len("event:"):].strip()
            elif line.startswith("data:"):
                data_lines.append(line[len("data:"):].strip())
        frames.append({"event": event_name, "data": "\n".join(data_lines)})
    return frames


def stream_body(client: TestClient, body: dict[str, Any]) -> str:
    """POSTs to the stream endpoint and returns the raw SSE text."""
    response = client.post(STREAM_URL, json=body)
    assert response.status_code == 200
    assert "text/event-stream" in response.headers["content-type"]
    return response.text


# ==============================================================================
# The new tool-progress frames
# ==============================================================================

class TestToolProgressFrames:
    """Protects the newly multiplexed tool_start / tool_end frames."""

    def test_tool_start_and_tool_end_frames_are_present(
        self, sync_client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Protects the reason these events exist: a 4-7s chain must not look frozen."""
        install_dispatcher(monkeypatch, ToolChainAgent())

        frames = parse_sse(stream_body(sync_client, payload()))
        names = [frame["event"] for frame in frames if frame["event"]]

        assert names.count("tool_start") == 2
        assert names.count("tool_end") == 2

    def test_tool_frames_carry_valid_json_with_the_expected_keys(
        self, sync_client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Protects the payload contract the widget renders its progress rows from.

        A missing `label` renders a blank row; a non-JSON payload throws inside the
        client's `onmessage`, which in most browsers kills the whole EventSource.
        """
        install_dispatcher(monkeypatch, ToolChainAgent())

        frames = parse_sse(stream_body(sync_client, payload()))

        starts = [json.loads(frame["data"]) for frame in frames if frame["event"] == "tool_start"]
        ends = [json.loads(frame["data"]) for frame in frames if frame["event"] == "tool_end"]

        assert [start["tool"] for start in starts] == ["semantic_catalog_search", "check_stock_and_price"]
        assert all(isinstance(start["label"], str) and start["label"] for start in starts)
        assert [end["tool"] for end in ends] == ["semantic_catalog_search", "check_stock_and_price"]
        assert all(end["ok"] is True for end in ends)

    def test_tool_frames_carry_the_routing_identifiers(
        self, sync_client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Protects multi-session clients from attributing progress to the wrong chat."""
        install_dispatcher(monkeypatch, ToolChainAgent())

        frames = parse_sse(stream_body(sync_client, payload()))
        bodies = [json.loads(f["data"]) for f in frames if f["event"] in {"tool_start", "tool_end"}]

        assert len(bodies) == 4
        assert all(body["session_id"] == "sess_sse_qa" for body in bodies)
        assert all(body["agent_id"] == "ecommerce" for body in bodies)

    def test_start_precedes_end_for_every_tool(
        self, sync_client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Protects per-tool ordering, which the shared single-consumer queue guarantees.

        Two independent writers into the response would race and could deliver an `end`
        before its `start`, leaving a progress row that never clears.
        """
        install_dispatcher(monkeypatch, ToolChainAgent())

        frames = parse_sse(stream_body(sync_client, payload()))
        sequence = [
            (frame["event"], json.loads(frame["data"])["tool"])
            for frame in frames
            if frame["event"] in {"tool_start", "tool_end"}
        ]

        assert len(sequence) == 4

        open_tools: set[str] = set()
        for event_name, tool in sequence:
            if event_name == "tool_start":
                assert tool not in open_tools, f"'{tool}' started twice without ending"
                open_tools.add(tool)
            else:
                assert tool in open_tools, f"'{tool}' ended before it started"
                open_tools.remove(tool)

        assert not open_tools, f"tools left without a tool_end frame: {open_tools}"

    def test_tool_frames_precede_the_answer_tokens(
        self, sync_client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Protects the user-visible sequence: progress first, then the answer.

        This is the property the single shared queue exists to guarantee; two separate
        writers could interleave progress rows into the middle of the prose.
        """
        install_dispatcher(monkeypatch, ToolChainAgent())

        frames = parse_sse(stream_body(sync_client, payload()))
        kinds = [
            "progress" if frame["event"] in {"tool_start", "tool_end"} else "data"
            for frame in frames
        ]
        last_progress = max(index for index, kind in enumerate(kinds) if kind == "progress")
        first_token = min(
            index
            for index, frame in enumerate(frames)
            if frame["event"] is None and frame["data"] != "[DONE]" and json.loads(frame["data"]).get("token")
        )

        assert last_progress < first_token


# ==============================================================================
# Backwards compatibility of the original contract
# ==============================================================================

class TestStreamBackwardsCompatibility:
    """Protects every part of the pre-existing SSE contract from the new frames."""

    def test_token_frames_are_still_anonymous_data_events(
        self, sync_client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Protects the frontend's `onmessage` handler.

        Token frames must stay anonymous `data:` events. Giving them a name would route
        them to a named listener the widget does not register, and the chat would render
        nothing at all while the request still returned 200.
        """
        install_dispatcher(monkeypatch, ToolChainAgent())

        frames = parse_sse(stream_body(sync_client, payload()))
        token_frames = [
            json.loads(frame["data"])
            for frame in frames
            if frame["event"] is None and frame["data"] != "[DONE]"
        ]

        assert [chunk["token"] for chunk in token_frames if not chunk["done"]] == [
            "The FastAPI ", "course ", "is available.",
        ]
        assert all(chunk["session_id"] == "sess_sse_qa" for chunk in token_frames)
        assert all(chunk["agent_id"] == "ecommerce" for chunk in token_frames)

    def test_done_chunk_is_still_emitted_with_metadata(
        self, sync_client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Protects the closing chunk clients use to stop their spinner."""
        install_dispatcher(monkeypatch, ToolChainAgent())

        frames = parse_sse(stream_body(sync_client, payload()))
        done_chunks = [
            json.loads(frame["data"])
            for frame in frames
            if frame["event"] is None and frame["data"] != "[DONE]" and json.loads(frame["data"])["done"]
        ]

        assert len(done_chunks) == 1
        assert done_chunks[0]["token"] == ""
        assert done_chunks[0]["metadata"]["total_tokens_yielded"] == 3
        assert "latency_ms" in done_chunks[0]["metadata"]

    def test_trailing_done_sentinel_is_the_last_frame(
        self, sync_client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Protects the `data: [DONE]` sentinel, verbatim and last.

        Clients written against the OpenAI-style convention close the connection on
        this exact string. Losing it leaves the widget waiting forever on a stream the
        server considers finished.
        """
        install_dispatcher(monkeypatch, ToolChainAgent())

        raw = stream_body(sync_client, payload())
        frames = parse_sse(raw)

        assert raw.endswith("data: [DONE]\n\n")
        assert frames[-1] == {"event": None, "data": "[DONE]"}
        assert frames[-2]["event"] is None
        assert json.loads(frames[-2]["data"])["done"] is True

    def test_progress_frames_do_not_inflate_the_token_count(
        self, sync_client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Protects the telemetry in the closing chunk from counting progress rows."""
        install_dispatcher(monkeypatch, ToolChainAgent())

        frames = parse_sse(stream_body(sync_client, payload()))
        done_chunk = json.loads(frames[-2]["data"])

        assert done_chunk["metadata"]["total_tokens_yielded"] == 3

    def test_stream_without_any_tool_calls_is_byte_compatible(
        self, sync_client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Protects the far more common no-tool turn from any new frames at all.

        Most portfolio and FAQ turns run no tools. Those streams must look exactly as
        they did before this change.
        """
        install_dispatcher(monkeypatch, ToollessAgent())

        frames = parse_sse(stream_body(sync_client, payload(agent_id="portfolio", message="hello")))

        assert all(frame["event"] is None for frame in frames), "no named events on a tool-less turn"
        assert frames[-1]["data"] == "[DONE]"
        assert json.loads(frames[-2]["data"])["done"] is True

    def test_legacy_agent_signature_is_still_supported(
        self, sync_client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Protects agents whose `process_stream` never learned about `event_sink`.

        Forwarding the sink unconditionally would raise TypeError for those agents and
        turn every one of their turns into a stream error.
        """
        install_dispatcher(monkeypatch, ToollessAgent())

        frames = parse_sse(stream_body(sync_client, payload(agent_id="portfolio", message="hello")))
        tokens = [
            json.loads(frame["data"])["token"]
            for frame in frames
            if frame["event"] is None and frame["data"] != "[DONE]"
        ]

        assert "".join(tokens) == "Hello I am the portfolio."


# ==============================================================================
# Failure inside the stream
# ==============================================================================

class TestStreamErrorHandling:
    """Protects the error contract when the agent fails mid-stream."""

    def test_mid_stream_failure_emits_an_error_event(
        self, sync_client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Protects clients from a stream that simply stops with no explanation.

        The response status is already 200 by the time the failure happens, so the only
        way to report it is an in-band `event: error` frame.
        """
        install_dispatcher(monkeypatch, ToolChainAgent(fail_midway=True))

        frames = parse_sse(stream_body(sync_client, payload()))
        error_frames = [json.loads(frame["data"]) for frame in frames if frame["event"] == "error"]

        assert len(error_frames) == 1
        assert error_frames[0]["status_code"] == 500
        assert error_frames[0]["done"] is True

    def test_progress_frames_emitted_before_a_failure_are_still_delivered(
        self, sync_client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Protects partial progress from being swallowed by the later failure.

        The events already queued describe work that genuinely happened; dropping them
        would leave the user with an unexplained error and no idea how far it got.
        """
        install_dispatcher(monkeypatch, ToolChainAgent(fail_midway=True))

        frames = parse_sse(stream_body(sync_client, payload()))
        names = [frame["event"] for frame in frames if frame["event"]]

        assert names.count("tool_start") == 2
        assert names.count("tool_end") == 2
        assert names[-1] == "error"

        error_payload = json.loads([f["data"] for f in frames if f["event"] == "error"][0])
        assert error_payload["status_code"] == 500
        assert error_payload["done"] is True


# ==============================================================================
# End-to-End Analytics SSE flow:
# POST /api/v1/chat/stream -> AgentDispatcher -> AnalyticsAgent -> execute_tool -> DjangoAPIService
# ==============================================================================

class _FakeToolCall:
    def __init__(self, name: str, args: dict[str, Any]) -> None:
        self.name = name
        self.args = args


class _FakePart:
    def __init__(self, function_call: Any = None, text: str | None = None) -> None:
        self.function_call = function_call
        self.text = text


class _FakeContent:
    def __init__(self, parts: list[_FakePart]) -> None:
        self.parts = parts


class _FakeCandidate:
    def __init__(self, parts: list[_FakePart]) -> None:
        self.content = _FakeContent(parts)


class _FakeLLMResponse:
    def __init__(self, parts: list[_FakePart]) -> None:
        self.candidates = [_FakeCandidate(parts)]


class _ScriptedAnalyticsLLM:
    """Minimal LLM double driving real AnalyticsAgent tool calls inside SSE E2E tests."""

    is_available = True

    def __init__(self, steps: list[list[_FakePart]]) -> None:
        self._steps = list(steps)
        self.calls = 0
        self.offered_tool_names: list[list[str]] = []
        self.observed_contents: list[Any] = []

    async def generate_raw(
        self,
        contents: Any,
        system_instruction: Any = None,
        model: Any = None,
        tools: Any = None,
        **kwargs: Any,
    ) -> _FakeLLMResponse:
        self.calls += 1
        self.observed_contents.append(list(contents))
        names: list[str] = []
        if tools:
            for group in tools:
                for decl in group.get("function_declarations", []):
                    names.append(decl["name"])
        self.offered_tool_names.append(names)
        idx = min(self.calls - 1, len(self._steps) - 1)
        return _FakeLLMResponse(self._steps[idx])


class TestAnalyticsStreamEndToEnd:
    """Connects FastAPI SSE, AgentDispatcher auth, AnalyticsAgent, execute_tool, and DjangoAPIService."""

    def test_analytics_stream_e2e_staff_profitability_and_sql_sandbox(
        self,
        sync_client: TestClient,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        import httpx
        from app.agents.analytics import AnalyticsAgent
        from app.services import django_api as django_api_module
        from app.services.django_api import DjangoAPIService

        from tests.conftest import TEST_DJANGO_BACKEND_URL, TEST_INTERNAL_SECRET

        captured: list[dict[str, Any]] = []

        def handler(request: httpx.Request) -> httpx.Response:
            raw_body = request.content.decode("utf-8") if request.content else ""
            captured.append(
                {
                    "method": request.method,
                    "path": request.url.path,
                    "params": dict(request.url.params),
                    "secret": request.headers.get("X-Internal-Secret"),
                    "authorization": request.headers.get("Authorization"),
                    "json": json.loads(raw_body) if raw_body else None,
                }
            )
            if request.url.path == "/api/v1/internal/auth/validate-token/":
                return httpx.Response(
                    200,
                    json={
                        "valid": True,
                        "user": {
                            "id": 42,
                            "username": "bi_staff",
                            "is_staff": True,
                            "is_superuser": False,
                        },
                    },
                )
            if request.url.path == "/api/v1/internal/analytics/margins/":
                return httpx.Response(
                    200,
                    json={
                        "status": "success",
                        "group_by": "category",
                        "overall_gross_margin_pct": 41.2,
                        "items": [
                            {"name": "Gaming", "gross_margin_pct": 28.5, "revenue_usd": 24300.0},
                            {"name": "Audio", "gross_margin_pct": 46.8, "revenue_usd": 36950.0},
                        ],
                    },
                )
            if request.url.path == "/api/v1/internal/query/raw-read/":
                return httpx.Response(
                    200,
                    json={
                        "status": "success",
                        "sandbox_mode": "read_only",
                        "columns": ["category", "item_count"],
                        "data": [["Gaming", 3], ["Audio", 3]],
                        "rows_returned": 2,
                    },
                )
            return httpx.Response(404, json={"detail": f"unexpected path {request.url.path}"})

        transport = httpx.MockTransport(handler)

        def _e2e_ensure_client(self_svc: DjangoAPIService) -> httpx.AsyncClient:
            if self_svc._client is None or self_svc._client.is_closed:
                self_svc._client = httpx.AsyncClient(
                    base_url=self_svc.base_url,
                    headers=self_svc._headers,
                    timeout=self_svc.timeout,
                    transport=transport,
                )
            return self_svc._client

        monkeypatch.setattr(DjangoAPIService, "_ensure_client", _e2e_ensure_client)
        django_service = DjangoAPIService(base_url=TEST_DJANGO_BACKEND_URL, internal_secret=TEST_INTERNAL_SECRET)
        django_api_module._django_service = django_service

        sql = "SELECT category, COUNT(*) AS item_count FROM catalog_item GROUP BY category"
        llm = _ScriptedAnalyticsLLM(
            steps=[
                [_FakePart(function_call=_FakeToolCall("get_product_profitability", {"group_by": "category", "limit": 5}))],
                [_FakePart(function_call=_FakeToolCall("execute_raw_sql_sandbox", {"sql_query": sql, "max_rows": 20}))],
                [_FakePart(text="Gaming has the lowest gross margin at 28.5% across 3 items.")],
            ]
        )
        agent = AnalyticsAgent(llm_service=llm, django_service=django_service)
        install_dispatcher(monkeypatch, agent)

        raw = stream_body(
            sync_client,
            {
                "agent_id": "analytics",
                "session_id": "sess_e2e_analytics_ok",
                "message": "Which category has the lowest profit margin and how many items are in each?",
                "user_token": "jwt-staff-e2e",
                "stream": True,
            },
        )
        frames = parse_sse(raw)

        tool_events = [(f["event"], json.loads(f["data"])) for f in frames if f["event"] in ("tool_start", "tool_end")]
        assert [(name, ev["tool"]) for name, ev in tool_events] == [
            ("tool_start", "get_product_profitability"),
            ("tool_end", "get_product_profitability"),
            ("tool_start", "execute_raw_sql_sandbox"),
            ("tool_end", "execute_raw_sql_sandbox"),
        ]
        assert tool_events[1][1]["ok"] is True
        assert tool_events[3][1]["ok"] is True

        assert "execute_raw_sql_sandbox" in llm.offered_tool_names[0]
        token_text = "".join(
            json.loads(f["data"])["token"]
            for f in frames
            if f["event"] is None and f["data"] != "[DONE]"
        )
        assert "28.5%" in token_text
        assert frames[-1]["data"] == "[DONE]"

        # Verify wire calls made by AgentDispatcher + execute_tool -> DjangoAPIService
        paths = [c["path"] for c in captured]
        assert paths == [
            "/api/v1/internal/auth/validate-token/",
            "/api/v1/internal/analytics/margins/",
            "/api/v1/internal/query/raw-read/",
        ]
        assert all(c["secret"] == TEST_INTERNAL_SECRET for c in captured)
        assert captured[1]["params"] == {"group_by": "category", "limit": "5"}
        assert captured[1]["authorization"] == "Bearer jwt-staff-e2e"
        assert captured[2]["json"] == {"sql_query": sql, "max_rows": 20}
        assert captured[2]["authorization"] == "Bearer jwt-staff-e2e"

    def test_analytics_stream_e2e_upstream_403_surfaces_tool_error_without_mock_fallback(
        self,
        sync_client: TestClient,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        import httpx
        from app.agents.analytics import AnalyticsAgent
        from app.services import django_api as django_api_module
        from app.services.django_api import DjangoAPIService

        from tests.conftest import TEST_DJANGO_BACKEND_URL, TEST_INTERNAL_SECRET

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/api/v1/internal/auth/validate-token/":
                return httpx.Response(
                    200,
                    json={
                        "valid": True,
                        "user": {"id": 42, "username": "bi_staff", "is_staff": True, "is_superuser": False},
                    },
                )
            if request.url.path == "/api/v1/internal/analytics/margins/":
                return httpx.Response(403, json={"detail": "Forbidden by upstream policy"})
            return httpx.Response(404, json={"detail": "unexpected"})

        transport = httpx.MockTransport(handler)

        def _err_ensure_client(self_svc: DjangoAPIService) -> httpx.AsyncClient:
            if self_svc._client is None or self_svc._client.is_closed:
                self_svc._client = httpx.AsyncClient(
                    base_url=self_svc.base_url,
                    headers=self_svc._headers,
                    timeout=self_svc.timeout,
                    transport=transport,
                )
            return self_svc._client

        monkeypatch.setattr(DjangoAPIService, "_ensure_client", _err_ensure_client)
        django_service = DjangoAPIService(base_url=TEST_DJANGO_BACKEND_URL, internal_secret=TEST_INTERNAL_SECRET)
        django_api_module._django_service = django_service

        llm = _ScriptedAnalyticsLLM(
            steps=[
                [_FakePart(function_call=_FakeToolCall("get_product_profitability", {"group_by": "category"}))],
                [_FakePart(text="I cannot access profitability data right now because the upstream service returned an error.")],
            ]
        )
        agent = AnalyticsAgent(llm_service=llm, django_service=django_service)
        install_dispatcher(monkeypatch, agent)

        raw = stream_body(
            sync_client,
            {
                "agent_id": "analytics",
                "session_id": "sess_e2e_analytics_err",
                "message": "Which category has the lowest profit margin?",
                "user_token": "jwt-staff-e2e",
                "stream": True,
            },
        )
        frames = parse_sse(raw)
        tool_end_events = [json.loads(f["data"]) for f in frames if f["event"] == "tool_end"]
        assert len(tool_end_events) == 1
        assert tool_end_events[0]["tool"] == "get_product_profitability"
        assert tool_end_events[0]["ok"] is False

        # The error payload (HTTP 403), not a fake fallback ranking, must reach the second LLM turn.
        second_turn_transcript = json.dumps(llm.observed_contents[1], default=str)
        assert "HTTP 403" in second_turn_transcript
        assert "Django Margins Analytics Engine (Fallback)" not in second_turn_transcript

    def test_analytics_stream_e2e_non_staff_rejected_before_stream(
        self,
        sync_client: TestClient,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        import httpx
        from app.agents.analytics import AnalyticsAgent
        from app.services import django_api as django_api_module
        from app.services.django_api import DjangoAPIService

        from tests.conftest import TEST_DJANGO_BACKEND_URL, TEST_INTERNAL_SECRET

        called_paths: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            called_paths.append(request.url.path)
            if request.url.path == "/api/v1/internal/auth/validate-token/":
                return httpx.Response(
                    200,
                    json={
                        "valid": True,
                        "user": {"id": 99, "username": "regular_buyer", "is_staff": False, "is_superuser": False},
                    },
                )
            return httpx.Response(500, json={"detail": "should never reach downstream analytics"})

        transport = httpx.MockTransport(handler)

        def _non_staff_ensure_client(self_svc: DjangoAPIService) -> httpx.AsyncClient:
            if self_svc._client is None or self_svc._client.is_closed:
                self_svc._client = httpx.AsyncClient(
                    base_url=self_svc.base_url,
                    headers=self_svc._headers,
                    timeout=self_svc.timeout,
                    transport=transport,
                )
            return self_svc._client

        monkeypatch.setattr(DjangoAPIService, "_ensure_client", _non_staff_ensure_client)
        django_service = DjangoAPIService(base_url=TEST_DJANGO_BACKEND_URL, internal_secret=TEST_INTERNAL_SECRET)
        django_api_module._django_service = django_service

        llm = _ScriptedAnalyticsLLM(steps=[[_FakePart(text="should never run")]])
        agent = AnalyticsAgent(llm_service=llm, django_service=django_service)
        install_dispatcher(monkeypatch, agent)

        response = sync_client.post(
            STREAM_URL,
            json={
                "agent_id": "analytics",
                "session_id": "sess_e2e_analytics_403",
                "message": "Show margins by category",
                "user_token": "jwt-customer-e2e",
                "stream": True,
            },
        )
        assert response.status_code == 403
        assert llm.calls == 0
        assert called_paths == ["/api/v1/internal/auth/validate-token/"]
