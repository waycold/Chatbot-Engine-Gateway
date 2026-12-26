"""Unit tests for strict explicit AgentDispatcher.resolve_agent lookup."""
from typing import Any, AsyncGenerator

import pytest

from app.agents.base import BaseAgent
from app.agents.dispatcher import AgentDispatcher
from app.schemas.payload import ChatRequest, ChatResponse


class _DummyAgent(BaseAgent):
    """Minimal concrete agent stub for dispatcher lookup tests."""

    def __init__(self, agent_id: str) -> None:
        super().__init__(agent_id=agent_id, name=f"{agent_id} stub")

    async def process(self, request: ChatRequest) -> ChatResponse:
        return ChatResponse(agent_id=self.agent_id, session_id=request.session_id, message="ok")

    async def process_stream(
        self, request: ChatRequest, *, event_sink: Any = None,
    ) -> AsyncGenerator[str, None]:
        yield "ok"


@pytest.fixture(scope="module")
def dispatcher() -> AgentDispatcher:
    """Dispatcher registered with the three canonical agent IDs."""
    d = AgentDispatcher(auto_register=False)
    for agent_id in ("portfolio", "ecommerce", "analytics"):
        d.register(agent_id, _DummyAgent(agent_id))
    return d


class TestResolveAgentStrictLookup:
    """Verifies resolve_agent uses exact normalized lookup with no intent fallback."""

    @pytest.mark.parametrize(
        ("requested_id", "expected_id"),
        [
            ("portfolio", "portfolio"),
            ("ecommerce", "ecommerce"),
            ("analytics", "analytics"),
            ("  ECOMMERCE  ", "ecommerce"),
            ("Portfolio", "portfolio"),
            (" Analytics\n", "analytics"),
        ],
    )
    def test_resolve_agent_matches_registered_id_with_normalization(
        self,
        dispatcher: AgentDispatcher,
        requested_id: str,
        expected_id: str,
    ) -> None:
        resolved = dispatcher.resolve_agent(requested_id, message="revenue de mis productos")
        assert resolved.agent_id == expected_id

    @pytest.mark.parametrize(
        "requested_id",
        [
            None,
            "",
            "   ",
            "auto",
            "AUTO",
            "default",
            "general",
            "unknown",
            "nonexistent",
        ],
    )
    def test_resolve_agent_rejects_empty_and_unregistered_ids(
        self,
        dispatcher: AgentDispatcher,
        requested_id: str | None,
    ) -> None:
        with pytest.raises(KeyError):
            dispatcher.resolve_agent(requested_id, message="top 5 best-selling products")

    def test_removed_intent_classification_symbols_are_absent(self) -> None:
        import app.agents.dispatcher as dispatcher_module

        assert not hasattr(dispatcher_module, "ECOMMERCE_KEYWORDS")
        assert not hasattr(dispatcher_module, "ANALYTICS_KEYWORDS")
        assert not hasattr(dispatcher_module, "STRONG_TOOL_HINTS")
        assert not hasattr(dispatcher_module, "_matches_any")
        assert not hasattr(dispatcher_module, "get_strong_tool_hint")
        assert not hasattr(AgentDispatcher, "classify_intent")
