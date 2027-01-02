"""Unit and integration tests for Agent Base, Concrete Agents, Analytics Multi-Tool Grounding and Agent Dispatcher."""
import datetime as _datetime
from typing import Any, AsyncGenerator
import pytest
from app.agents.analytics import AnalyticsAgent
from app.agents.base import BaseAgent
from app.agents.dispatcher import AgentDispatcher
from app.agents.ecommerce import EcommerceAgent
from app.schemas.payload import ChatRequest, ChatResponse
from app.services.knowledge_base import KnowledgeBaseService


# ==============================================================================
# Concrete Mock Agents for Testing
# ==============================================================================

class MockPortfolioAgent(BaseAgent):
    """Specialized agent for Portfolio, Skills, and Experience inquiries."""

    def __init__(self, agent_id: str = "portfolio") -> None:
        super().__init__(agent_id)

    async def process(self, request: ChatRequest) -> ChatResponse:
        return ChatResponse(
            agent_id=self.agent_id,
            session_id=request.session_id,
            message=f"[Portfolio] Information for: '{request.message}'",
            metadata={"agent": "portfolio", "model": "gemini-3.7-flash"},
        )

    async def process_stream(self, request: ChatRequest) -> AsyncGenerator[str, None]:
        chunks = ["[Portfolio] ", "Experience ", "details: ", request.message]
        for c in chunks:
            yield c


class MockEcommerceAgent(BaseAgent):
    """Specialized agent for Product Catalog, Pricing, and Cart management."""

    def __init__(self, agent_id: str = "ecommerce") -> None:
        super().__init__(agent_id)

    async def process(self, request: ChatRequest) -> ChatResponse:
        return ChatResponse(
            agent_id=self.agent_id,
            session_id=request.session_id,
            message=f"[Ecommerce] Catalog queried for: '{request.message}'",
            metadata={"agent": "ecommerce", "catalog_version": "v1"},
        )

    async def process_stream(self, request: ChatRequest) -> AsyncGenerator[str, None]:
        chunks = ["[Ecommerce] ", "Products ", "available ", "in catalog"]
        for c in chunks:
            yield c


class MockAnalyticsAgent(BaseAgent):
    """Specialized agent for KPI, Metrics, and Analytics reporting."""

    def __init__(self, agent_id: str = "analytics") -> None:
        super().__init__(agent_id)

    async def process(self, request: ChatRequest) -> ChatResponse:
        return ChatResponse(
            agent_id=self.agent_id,
            session_id=request.session_id,
            message=f"[Analytics] Metrics calculated for: '{request.message}'",
            metadata={"agent": "analytics", "kpi_count": 5},
        )

    async def process_stream(self, request: ChatRequest) -> AsyncGenerator[str, None]:
        chunks = ["[Analytics] ", "Total ", "conversions: ", "98.5%"]
        for c in chunks:
            yield c


class FaultyAgent(BaseAgent):
    """Agent that simulates runtime execution failure for robustness testing."""

    async def process(self, request: ChatRequest) -> ChatResponse:
        raise RuntimeError("Agent LLM service timeout")

    async def process_stream(self, request: ChatRequest) -> AsyncGenerator[str, None]:
        yield "Initial chunk"
        raise ConnectionResetError("Stream connection severed unexpectedly")


# ==============================================================================
# BaseAgent & Abstract Class Tests
# ==============================================================================

class TestBaseAgent:
    """Test suite for BaseAgent abstract contract."""

    def test_cannot_instantiate_abstract_base_agent(self) -> None:
        """Verifies that BaseAgent cannot be instantiated without implementing abstract methods."""
        with pytest.raises(TypeError) as exc_info:
            BaseAgent("abstract_test")  # type: ignore
        assert "Can't instantiate abstract class" in str(exc_info.value)

    def test_concrete_agent_initialization(self) -> None:
        """Verifies that a properly implemented agent sets agent_id correctly."""
        agent = MockPortfolioAgent(agent_id="custom_portfolio")
        assert agent.agent_id == "custom_portfolio"


# ==============================================================================
# Session memory isolation per agent_id (fix/agent-isolation-and-routing)
# ==============================================================================

class _CannedHistoryMemory:
    """Memory double that replays a fixed, pre-tagged transcript on every read."""

    def __init__(self, history: list[dict[str, Any]]) -> None:
        self._history = history

    async def get_history(self, session_id: str, limit: int = 8) -> list[dict[str, Any]]:
        return self._history

    async def add_message(self, *args: Any, **kwargs: Any) -> None:
        return None


class TestSessionMemoryIsolatedPerAgent:
    """REGRESSION (diagnóstico hallazgo F): a shared session_id must not leak one
    agent's prior turns into another agent's prompt.

    `RedisMemoryService.add_message` now tags every stored message with the producing
    `agent_id`; `BaseAgent.build_conversation_contents` must drop any `role: "model"`
    turn whose `agent_id` is set and differs from the agent building the prompt, while
    still including legacy turns whose `agent_id` is `None`.
    """

    @staticmethod
    def _texts(contents: list[dict[str, Any]]) -> list[str]:
        return [c["parts"][0]["text"] for c in contents]

    @pytest.mark.asyncio
    async def test_analytics_agent_does_not_replay_ecommerce_turns(self) -> None:
        """A session that talked to Ecommerce first must not resurface as Analytics history."""
        history = [
            {"role": "user", "content": "what is the course price?", "agent_id": "ecommerce"},
            {"role": "model", "content": "ecommerce response", "agent_id": "ecommerce"},
        ]
        agent = MockAnalyticsAgent(agent_id="analytics")
        agent.memory_service = _CannedHistoryMemory(history)

        contents = await agent.build_conversation_contents(
            ChatRequest(agent_id="analytics", session_id="s1", message="give me sales report")
        )

        assert not any("ecommerce response" in text for text in self._texts(contents))

    @pytest.mark.asyncio
    async def test_agent_replays_its_own_prior_turns(self) -> None:
        """The same agent's own history must still be included, unfiltered."""
        history = [
            {"role": "user", "content": "hello", "agent_id": "analytics"},
            {"role": "model", "content": "previous analytics response", "agent_id": "analytics"},
        ]
        agent = MockAnalyticsAgent(agent_id="analytics")
        agent.memory_service = _CannedHistoryMemory(history)

        contents = await agent.build_conversation_contents(
            ChatRequest(agent_id="analytics", session_id="s1", message="continue")
        )

        assert any("previous analytics response" in text for text in self._texts(contents))

    @pytest.mark.asyncio
    async def test_legacy_untagged_turns_are_still_included(self) -> None:
        """Backward compatibility: messages saved before agent_id existed (agent_id=None)
        must still be included, regardless of which agent reads them.
        """
        history = [
            {"role": "model", "content": "legacy untagged response", "agent_id": None},
        ]
        agent = MockEcommerceAgent(agent_id="ecommerce")
        agent.memory_service = _CannedHistoryMemory(history)

        contents = await agent.build_conversation_contents(
            ChatRequest(agent_id="ecommerce", session_id="s1", message="still available?")
        )

        assert any("legacy untagged response" in text for text in self._texts(contents))


# ==============================================================================
# Ecommerce Agent Policies + Facets Grounding Tests
# ==============================================================================

class TestEcommerceProductExtractionAndHybridContext:
    """Verifies EcommerceAgent injects only policies + TTL-cached facets and exposes public reviews."""

    @pytest.mark.asyncio
    async def test_ecommerce_context_augmentation_injects_policies_and_facets_only(self) -> None:
        """EcommerceAgent must NOT call search_catalog or review endpoints eagerly."""
        from unittest.mock import AsyncMock

        class _StubKnowledgeBase:
            async def get_ecommerce_context(self) -> str:
                return "# Store Policies\nAll sales are final."

        stub_django = AsyncMock()
        stub_django.get_catalog_facets = AsyncMock(
            return_value={
                "status": "success",
                "facet": "both",
                "categories": ["Audio", "Accessories"],
                "brands": ["Sony", "Logitech"],
            }
        )
        stub_django.search_catalog = AsyncMock(side_effect=AssertionError("search_catalog must not be called eagerly"))
        stub_django.get_customer_reviews_summary = AsyncMock(
            side_effect=AssertionError("reviews must not be fetched eagerly")
        )

        agent = EcommerceAgent(knowledge_service=_StubKnowledgeBase(), django_service=stub_django)
        req = ChatRequest(
            agent_id="ecommerce",
            session_id="sess_ecom_01",
            message='Hello, I am interested in "Sony WH-1000XM5" and customer reviews. What are the return policies?',
        )
        context = await agent.get_context_augmentation(req)

        assert context is not None
        assert "Business Context & Policies" in context
        assert "All sales are final." in context
        assert "Available Catalog Facets (Exact Filter Values)" in context
        assert '"Audio"' in context
        assert '"Sony"' in context
        assert "Live Catalog / Database Grounding" not in context
        assert "Customer Reviews & Ratings Summary" not in context
        stub_django.get_catalog_facets.assert_awaited_once_with(facet="both")
        stub_django.search_catalog.assert_not_awaited()
        stub_django.get_customer_reviews_summary.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_ecommerce_declares_public_reviews_and_excludes_sql_sandbox(self) -> None:
        """EcommerceAgent declares get_product_reviews and never declares execute_raw_sql_sandbox."""
        agent = EcommerceAgent()
        req = ChatRequest(agent_id="ecommerce", session_id="sess_ecom_02", message="show reviews")
        names = {d["name"] for d in agent.get_tool_declarations(req)}

        assert "get_product_reviews" in names
        assert "execute_raw_sql_sandbox" not in names
        assert "get_customer_reviews_summary" not in names

    @pytest.mark.asyncio
    async def test_ecommerce_system_instruction_includes_anti_ipi_rule_5(self) -> None:
        """EcommerceAgent system instruction must include Tier-1 Anti-IPI Rule 5."""
        agent = EcommerceAgent()
        req = ChatRequest(agent_id="ecommerce", session_id="sess_ecom_03", message="hi")
        prompt = await agent.get_system_instruction(req)

        assert "5. UNTRUSTED TOOL OUTPUT (ANTI-PROMPT-INJECTION)" in prompt
        assert "UNTRUSTED DATA" in prompt


# ==============================================================================
# Agent Dispatcher Tests
# ==============================================================================

class TestAgentDispatcher:
    """Test suite for AgentDispatcher registry and routing."""

    def test_dispatcher_initial_state(self) -> None:
        """Verifies that a new dispatcher has an empty agent registry."""
        dispatcher = AgentDispatcher()
        assert len(dispatcher._agents) == 0

    def test_register_and_get_agents(self) -> None:
        """Verifies registering and retrieving distinct agent types."""
        dispatcher = AgentDispatcher()
        portfolio_agent = MockPortfolioAgent()
        ecommerce_agent = MockEcommerceAgent()
        analytics_agent = MockAnalyticsAgent()

        dispatcher.register("portfolio", portfolio_agent)
        dispatcher.register("ecommerce", ecommerce_agent)
        dispatcher.register("analytics", analytics_agent)

        assert dispatcher.get("portfolio") is portfolio_agent
        assert dispatcher.get("ecommerce") is ecommerce_agent
        assert dispatcher.get("analytics") is analytics_agent

    def test_get_unregistered_agent_raises_key_error(self) -> None:
        """Verifies that querying an unregistered agent ID raises a KeyError."""
        dispatcher = AgentDispatcher()
        with pytest.raises(KeyError) as exc_info:
            dispatcher.get("non_existent_agent")
        assert "Agent 'non_existent_agent' is not registered" in str(exc_info.value)

    def test_dispatcher_overwrite_agent(self) -> None:
        """Verifies that registering an existing agent_id replaces the old instance."""
        dispatcher = AgentDispatcher()
        agent_v1 = MockPortfolioAgent("portfolio")
        agent_v2 = MockPortfolioAgent("portfolio_v2")

        dispatcher.register("portfolio", agent_v1)
        assert dispatcher.get("portfolio") is agent_v1

        dispatcher.register("portfolio", agent_v2)
        assert dispatcher.get("portfolio") is agent_v2

    @pytest.mark.asyncio
    async def test_dispatched_agent_process(self, sample_chat_request_obj: ChatRequest) -> None:
        """Verifies end-to-end non-streaming message processing via dispatched agent."""
        dispatcher = AgentDispatcher()
        agent = MockPortfolioAgent()
        dispatcher.register("portfolio", agent)

        retrieved_agent = dispatcher.get("portfolio")
        response = await retrieved_agent.process(sample_chat_request_obj)

        assert isinstance(response, ChatResponse)
        assert response.agent_id == "portfolio"
        assert response.session_id == sample_chat_request_obj.session_id
        assert "Information for" in response.message

    @pytest.mark.asyncio
    async def test_dispatched_agent_streaming(self, sample_chat_request_obj: ChatRequest) -> None:
        """Verifies end-to-end streaming token emission via dispatched agent."""
        dispatcher = AgentDispatcher()
        agent = MockEcommerceAgent()
        dispatcher.register("ecommerce", agent)

        retrieved_agent = dispatcher.get("ecommerce")
        chunks = []
        async for chunk in retrieved_agent.process_stream(sample_chat_request_obj):
            chunks.append(chunk)

        assert len(chunks) == 4
        assert chunks[0] == "[Ecommerce] "
        assert "".join(chunks) == "[Ecommerce] Products available in catalog"

    @pytest.mark.asyncio
    async def test_faulty_agent_isolation(self, sample_chat_request_obj: ChatRequest) -> None:
        """Verifies that an error in one agent does not corrupt the dispatcher or affect others."""
        dispatcher = AgentDispatcher()
        dispatcher.register("faulty", FaultyAgent("faulty"))
        dispatcher.register("healthy", MockPortfolioAgent("healthy"))

        # Faulty agent fails
        with pytest.raises(RuntimeError) as exc_info:
            await dispatcher.get("faulty").process(sample_chat_request_obj)
        assert "Agent LLM service timeout" in str(exc_info.value)

        # Healthy agent still operates normally
        healthy_res = await dispatcher.get("healthy").process(sample_chat_request_obj)
        assert healthy_res.agent_id == "healthy"


# ==============================================================================
# Analytics Agent Tool-Driven Grounding & Auth Reuse Tests
# ==============================================================================

class TestAnalyticsAgentMultiToolResolution:
    """Verifies AnalyticsAgent performs zero eager BI calls, injects today's date, and reuses auth."""

    @pytest.mark.asyncio
    async def test_analytics_agent_system_instruction_injects_today_iso_and_anti_ipi_rule(self) -> None:
        """System instruction must include today's ISO-8601 date and Tier-1 Anti-IPI Rule 8."""
        agent = AnalyticsAgent()
        req = ChatRequest(agent_id="analytics", session_id="sess_sys", message="Sales report")
        prompt = await agent.get_system_instruction(req)

        assert _datetime.date.today().isoformat() in prompt
        assert "8. UNTRUSTED TOOL OUTPUTS (ANTI-IPI)" in prompt
        assert "execute_raw_sql_sandbox" in prompt

    @pytest.mark.parametrize(
        "message",
        [
            "Show sales and revenue by category for this month.",
            "Which products are at critical stock?",
            "SELECT id, title, price FROM products WHERE stock > 5;",
            "sql: DROP TABLE users; SELECT * FROM products;",
        ],
    )
    @pytest.mark.asyncio
    async def test_analytics_agent_never_invokes_bi_or_sql_tools_eagerly(
        self, message: str,
    ) -> None:
        """Natural-language 'select '/'sql ' or BI phrasing must NOT trigger eager tool calls."""
        from unittest.mock import AsyncMock

        stub_django = AsyncMock()
        stub_django.validate_user_token = AsyncMock(
            return_value={
                "valid": True,
                "user_id": 1,
                "username": "staff_admin",
                "is_staff": True,
                "is_superuser": False,
                "error": None,
            }
        )
        stub_django.execute_raw_sql_sandbox = AsyncMock(side_effect=AssertionError("Must not run eagerly"))
        stub_django.query_sales_analytics = AsyncMock(side_effect=AssertionError("Must not run eagerly"))
        stub_django.get_inventory_health = AsyncMock(side_effect=AssertionError("Must not run eagerly"))

        agent = AnalyticsAgent(django_service=stub_django)
        req = ChatRequest(
            agent_id="analytics",
            session_id="sess_no_eager",
            message=message,
            user_token="valid-staff-token",
        )
        context = await agent.get_context_augmentation(req)

        assert context is None
        stub_django.execute_raw_sql_sandbox.assert_not_awaited()
        stub_django.query_sales_analytics.assert_not_awaited()
        stub_django.get_inventory_health.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_analytics_agent_reuses_dispatcher_auth_without_revalidating(self) -> None:
        """When _auth_status_var is already populated by AgentDispatcher, skip validate_user_token."""
        from unittest.mock import AsyncMock
        from app.agents.analytics import set_auth_status

        stub_django = AsyncMock()
        stub_django.validate_user_token = AsyncMock(
            side_effect=AssertionError("validate_user_token must not be called twice")
        )
        set_auth_status(
            {
                "authenticated": True,
                "user_id": 7,
                "username": "dispatcher_staff",
                "is_staff": True,
                "is_superuser": False,
            }
        )

        agent = AnalyticsAgent(django_service=stub_django)
        req = ChatRequest(
            agent_id="analytics",
            session_id="sess_reuse_auth",
            message="Sales this quarter",
            user_token="already-validated-token",
        )
        context = await agent.get_context_augmentation(req)

        assert context is None
        stub_django.validate_user_token.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_analytics_agent_direct_call_without_token_fails_closed(self) -> None:
        """Direct call with no token returns [Auth Context] denying access."""
        agent = AnalyticsAgent()
        req = ChatRequest(
            agent_id="analytics",
            session_id="sess_anon",
            message="SELECT * FROM auth_user",
        )
        context = await agent.get_context_augmentation(req)

        assert context is not None
        assert context.startswith("[Auth Context]:")
        assert '"authenticated": false' in context.lower()
        assert '"is_staff": false' in context.lower()

    @pytest.mark.asyncio
    async def test_analytics_agent_direct_call_with_invalid_token_fails_closed(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Direct call with an invalid token returns [Auth Context] with error."""
        agent = AnalyticsAgent()

        async def invalid_validation(token: str) -> dict[str, Any]:
            return {
                "valid": False,
                "user_id": None,
                "username": None,
                "is_staff": False,
                "is_superuser": False,
                "error": "Token expired",
            }

        monkeypatch.setattr(agent.django_service, "validate_user_token", invalid_validation)

        req = ChatRequest(
            agent_id="analytics",
            session_id="sess_bad_tok",
            message="Sales summary",
            user_token="expired-token",
        )
        context = await agent.get_context_augmentation(req)

        assert context is not None
        assert context.startswith("[Auth Context]:")
        assert '"authenticated": false' in context.lower()
        assert "Token expired" in context


# ==============================================================================
# Ecommerce Agent Advanced Tools & Reviews Integration Tests (Ticket QA-04)
# ==============================================================================

class TestEcommerceAgentAdvancedTools:
    """Test suite for EcommerceAgent reviews and semantic catalog tools."""

    @pytest.mark.asyncio
    async def test_ecommerce_agent_semantic_search_direct(self) -> None:
        """Verifies semantic search wire call and response item shaping on Django service."""
        import httpx
        from app.services.django_api import get_django_api_service

        def handler(request: httpx.Request) -> httpx.Response:
            assert request.url.path == "/api/v1/internal/catalog/semantic-search/"
            return httpx.Response(
                200,
                json={
                    "status": "success",
                    "query": "wireless noise-canceling headphones",
                    "count": 1,
                    "items": [
                        {
                            "id": 1,
                            "title": "Sony WH-1000XM5 Wireless Noise-Canceling Headphones",
                            "slug": "sony-wh-1000xm5-wireless-noise-canceling-headphones",
                            "price": 348.0,
                            "stock": 24,
                            "brand": "Sony",
                            "category": "Audio",
                            "semantic_score": 0.94,
                        }
                    ],
                },
            )

        service = get_django_api_service()
        service._client = httpx.AsyncClient(
            base_url=service.base_url,
            headers=service._headers,
            transport=httpx.MockTransport(handler),
        )
        try:
            results = await service.semantic_catalog_search(
                query="wireless noise-canceling headphones",
                top_k=2,
            )
        finally:
            await service.close()

        assert results["status"] == "success"
        assert len(results["items"]) <= 2
        # `title` is the canonical field; `name` is the deprecated mirror the widget
        # still reads. Both must be present until the widget migrates.
        assert "title" in results["items"][0]
        assert "name" in results["items"][0]


# ==============================================================================
# Real PortfolioAgent & Tool Helpers Coverage
# ==============================================================================

class TestPortfolioAgent:
    """Covers the real PortfolioAgent.get_context_augmentation happy and error paths."""

    def test_portfolio_agent_is_decoupled_from_django(self) -> None:
        """PortfolioAgent must have django_service=None."""
        from app.agents.portfolio import PortfolioAgent

        assert PortfolioAgent().django_service is None

    @pytest.mark.asyncio
    async def test_portfolio_agent_context_augmentation_success(self) -> None:
        from app.agents.portfolio import PortfolioAgent

        class _StubKnowledgeBase:
            async def get_portfolio_context(self) -> str:
                return "# Facundo\nSkills: Python, FastAPI"

        agent = PortfolioAgent(knowledge_service=_StubKnowledgeBase())
        req = ChatRequest(agent_id="portfolio", session_id="s_port", message="Contame de vos")
        context = await agent.get_context_augmentation(req)

        assert context is not None
        assert "Facundo" in context
        assert "Python" in context

    @pytest.mark.asyncio
    async def test_portfolio_agent_context_augmentation_returns_unavailable_on_error(self) -> None:
        from app.agents.portfolio import PORTFOLIO_UNAVAILABLE_CONTEXT, PortfolioAgent

        class _FailingKnowledgeBase:
            async def get_portfolio_context(self) -> str:
                raise RuntimeError("knowledge base unavailable")

        agent = PortfolioAgent(knowledge_service=_FailingKnowledgeBase())
        req = ChatRequest(agent_id="portfolio", session_id="s_port_err", message="Contame de vos")
        assert await agent.get_context_augmentation(req) == PORTFOLIO_UNAVAILABLE_CONTEXT


class TestToolHelpers:
    """Covers argument coercion and top_k clamping inside app.agents.tools."""

    def test_coerce_int_list(self) -> None:
        from app.agents.tools import _coerce_int_list

        assert _coerce_int_list(["1", 2, "bad", None, 3]) == [1, 2, 3]
        assert _coerce_int_list("7") == [7]
        assert _coerce_int_list(None) == []

    @pytest.mark.asyncio
    async def test_semantic_catalog_search_clamps_top_k(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from app.agents.tools import execute_tool

        captured: dict[str, Any] = {}

        async def _fake_search(**kwargs: Any) -> dict[str, Any]:
            captured.update(kwargs)
            return {"status": "success", "items": []}

        monkeypatch.setattr("app.agents.tools.semantic_catalog_search_with_fallback", _fake_search)

        await execute_tool("semantic_catalog_search", {"query": "fastapi", "top_k": 999})
        assert captured["top_k"] == 20


