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
# Ecommerce Agent Product Extraction & Hybrid Context Tests (Ticket BE-02 & BE-04)
# ==============================================================================

class TestEcommerceProductExtractionAndHybridContext:
    """Test suite for Ticket BE-02 & BE-04: Product extraction, policies & hybrid context."""

    def test_extract_search_terms_quoted_product(self) -> None:
        """Verifies extraction of product names inside quotes and stripped price tags."""
        agent = EcommerceAgent()
        msg = 'Hola, me interesa el producto "Servicio Cloud AI" ($49.99)...'
        terms = agent.extract_search_terms(msg)
        assert len(terms) > 0
        assert terms[0] == "Servicio Cloud AI"

    def test_extract_search_terms_pattern_match(self) -> None:
        """Verifies extraction when user uses phrase 'producto ...' without quotes."""
        agent = EcommerceAgent()
        msg = "Quisiera consultar disponibilidad del producto Curso Avanzado de FastAPI y Microservicios"
        terms = agent.extract_search_terms(msg)
        assert len(terms) > 0
        assert any("Curso Avanzado de FastAPI" in t for t in terms)

    def test_extract_search_terms_meaningful_tokens(self) -> None:
        """Verifies extraction of tokenized keywords when no patterns or quotes match."""
        agent = EcommerceAgent()
        msg = "Buenas tardes, ¿tienen servidores cloud disponibles?"
        terms = agent.extract_search_terms(msg)
        lowered = [t.lower() for t in terms]
        assert len(terms) > 0
        assert any("servidores" in t or "cloud" in t for t in lowered)
        for stopword in ("buenas", "tardes", "tienen"):
            assert stopword not in lowered

    @pytest.mark.asyncio
    async def test_ecommerce_context_augmentation_with_hybrid_grounding(self) -> None:
        """Verifies that context augmentation generates structured hybrid context (External Policies + Database Grounding)."""
        class _StubKnowledgeBase:
            async def get_ecommerce_context(self) -> str:
                return "# Store Policies\nAll sales are final."

        agent = EcommerceAgent(knowledge_service=_StubKnowledgeBase())
        req = ChatRequest(
            agent_id="ecommerce",
            session_id="sess_ecom_01",
            message='Hello, I am interested in the product "DevOps Consulting" ($120.00)... What are the return policies?',
        )
        context = await agent.get_context_augmentation(req)
        assert context is not None
        assert "Business Context & Policies" in context
        assert "All sales are final." in context
        assert "Live Catalog / Database Grounding" in context
        assert "DevOps Consulting" in context

    @pytest.mark.asyncio
    async def test_ecommerce_context_augmentation_with_reviews_inquiry(self) -> None:
        """Verifies that asking for reviews attaches the customer reviews summary block."""
        agent = EcommerceAgent()
        req = ChatRequest(
            agent_id="ecommerce",
            session_id="sess_ecom_02",
            message="¿Qué opiniones y reseñas tienen los clientes sobre sus cursos?",
        )
        context = await agent.get_context_augmentation(req)
        assert context is not None
        assert "Customer Reviews & Ratings Summary" in context
        assert "average_rating" in context and "total_reviews" in context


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
# Analytics Agent Multi-Tool Intent Resolution & Tool Invocation Tests (Ticket QA-04)
# ==============================================================================

class TestAnalyticsAgentMultiToolResolution:
    """Test suite for AnalyticsAgent intent routing across the 8 specialized Django tools."""

    @pytest.mark.parametrize(
        "message,expected_tool,expected_metric",
        [
            (
                "Quisiera ver el reporte de ventas e ingresos por categoría de este mes.",
                "query_sales_analytics",
                "total_revenue_usd",
            ),
            (
                "¿Cuáles productos están en stock crítico o con riesgo de quiebre?",
                "get_inventory_health",
                "critical_stock_count",
            ),
            (
                "Mostrar análisis de rentabilidad, ganancias y margen porcentual por producto.",
                "get_product_profitability",
                "overall_gross_margin_pct",
            ),
            (
                "Revisar tasa de conversión del embudo (funnel) y carritos abandonados.",
                "get_funnel_and_cart_metrics",
                "cart_abandonment_rate_pct",
            ),
            (
                "Analizar métricas de clientes VIP y segmentos en riesgo de churn.",
                "get_customer_segmentation",
                "vip",
            ),
            (
                "¿Cuál es el resumen de opiniones, reseñas y calificación promedio de clientes?",
                "get_customer_reviews_summary",
                "average_rating",
            ),
        ],
        ids=["sales", "inventory", "margins", "funnel", "segmentation", "reviews"],
    )
    @pytest.mark.asyncio
    async def test_analytics_agent_read_only_intent_resolution(
        self, message: str, expected_tool: str, expected_metric: str,
    ) -> None:
        """Verifies read-only analytical intents invoke the expected tool and return real metrics."""
        agent = AnalyticsAgent()
        req = ChatRequest(
            agent_id="analytics",
            session_id="sess_analytics_intent",
            message=message,
        )
        context = await agent.get_context_augmentation(req)
        assert context is not None
        assert "tool_invoked" in context
        assert expected_tool in context
        assert expected_metric in context

    @pytest.mark.asyncio
    async def test_analytics_agent_sql_sandbox_safe_intent(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Verifies that SQL SELECT queries invoke execute_raw_sql_sandbox FOR STAFF.

        The token is now validated explicitly as staff instead of relying on the string
        "valid-analyst-token" happening to satisfy a permissive development fallback.
        That fallback was a security hole and has been closed, so without this stub the
        test would still pass — but through the BLOCKED branch, silently asserting the
        opposite of what its name claims. Pinning the staff identity keeps it testing the
        privileged path it was written for.
        """
        agent = AnalyticsAgent()

        async def staff_validation(token: str) -> dict[str, Any]:
            # The six normalized keys `validate_user_token` now always returns.
            # Privilege is Django's native `is_staff` / `is_superuser` booleans:
            # `auth_user` has no `role` column, and a role string authorizes nothing.
            return {
                "valid": True,
                "user_id": 1,
                "username": "admin_user",
                "is_staff": True,
                "is_superuser": False,
                "error": None,
            }

        monkeypatch.setattr(agent.django_service, "validate_user_token", staff_validation)

        req = ChatRequest(
            agent_id="analytics",
            session_id="sess_sql_01",
            message="Ejecuta la consulta: SELECT id, name, price, stock FROM products WHERE stock > 5;",
            user_token="valid-analyst-token",
        )
        context = await agent.get_context_augmentation(req)
        assert context is not None
        assert "execute_raw_sql_sandbox" in context
        assert "sandbox_mode" in context
        # The privileged branch really ran: a blocked result would carry blocked=true.
        assert '"blocked": true' not in context.lower()

    @pytest.mark.asyncio
    async def test_analytics_agent_sql_sandbox_blocks_destructive_sql(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Verifies that destructive SQL commands reach the sandbox guard and are blocked."""
        agent = AnalyticsAgent()

        async def staff_validation(token: str) -> dict[str, Any]:
            return {
                "valid": True,
                "user_id": 1,
                "username": "staff_analyst",
                "is_staff": True,
                "is_superuser": False,
                "error": None,
            }

        monkeypatch.setattr(agent.django_service, "validate_user_token", staff_validation)

        req = ChatRequest(
            agent_id="analytics",
            session_id="sess_sql_unsafe",
            message="Ejecuta: DROP TABLE users; SELECT * FROM products;",
            user_token="valid-staff-token",
        )
        context = await agent.get_context_augmentation(req)
        assert context is not None
        assert "Safety violation" in context

    @pytest.mark.asyncio
    async def test_analytics_agent_auth_status_propagation(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Verifies that a validated user_token identity propagates into analytics auth_context."""
        agent = AnalyticsAgent()

        async def staff_validation(token: str) -> dict[str, Any]:
            return {
                "valid": True,
                "user_id": 42,
                "username": "analyst_qa",
                "is_staff": True,
                "is_superuser": False,
                "error": None,
            }

        monkeypatch.setattr(agent.django_service, "validate_user_token", staff_validation)

        req = ChatRequest(
            agent_id="analytics",
            session_id="sess_auth_01",
            message="Dame el balance general de ventas",
            user_token="valid-jwt-token-qa-test",
        )
        context = await agent.get_context_augmentation(req)
        assert context is not None
        assert "auth_context" in context
        assert '"authenticated": true' in context.lower()
        assert "analyst_qa" in context


# ==============================================================================
# Ecommerce Agent Advanced Tools & Reviews Integration Tests (Ticket QA-04)
# ==============================================================================

class TestEcommerceAgentAdvancedTools:
    """Test suite for EcommerceAgent reviews and semantic catalog tools."""

    @pytest.mark.asyncio
    async def test_ecommerce_agent_semantic_search_direct(self) -> None:
        """Verifies semantic search functionality directly on Django service."""
        from app.services.django_api import get_django_api_service
        service = get_django_api_service()
        results = await service.semantic_catalog_search(
            query="arquitectura de microservicios distribuida con docker",
            top_k=2,
        )
        assert results["status"] == "success"
        assert len(results["items"]) <= 2
        # `title` is the canonical field; `name` is the deprecated mirror the widget
        # still reads. Both must be present until the widget migrates.
        assert "title" in results["items"][0]
        assert "name" in results["items"][0]


# ==============================================================================
# Analytics Agent Temporal & Date Range Extraction Tests (Ticket QA-05)
# ==============================================================================

class TestAnalyticsAgentDateRangeExtraction:
    """Test suite for AnalyticsAgent._extract_date_range natural-language temporal parsing."""

    def test_extract_explicit_iso_date_range(self) -> None:
        """Verifies parsing of explicit ISO date ranges."""
        d_from, d_to = AnalyticsAgent._extract_date_range("ventas desde 2025-01-01 hasta 2025-03-31")
        assert d_from == "2025-01-01"
        assert d_to == "2025-03-31"

    def test_extract_named_month_and_year_spanish(self) -> None:
        """Verifies parsing of Spanish month + year phrases."""
        d_from, d_to = AnalyticsAgent._extract_date_range("reporte de ventas de diciembre de 2025")
        assert d_from == "2025-12-01"
        assert d_to == "2025-12-31"

        d_from2, d_to2 = AnalyticsAgent._extract_date_range("ingresos de febrero 2024")
        assert d_from2 == "2024-02-01"
        assert d_to2 == "2024-02-29"  # 2024 is a leap year

    def test_extract_named_month_and_year_english(self) -> None:
        """Verifies parsing of English month + year phrases."""
        d_from, d_to = AnalyticsAgent._extract_date_range("sales in january 2025")
        assert d_from == "2025-01-01"
        assert d_to == "2025-01-31"

    def test_extract_quarter_format(self) -> None:
        """Verifies parsing of quarter expressions."""
        d_from, d_to = AnalyticsAgent._extract_date_range("kpis del Q1 2025")
        assert d_from == "2025-01-01"
        assert d_to == "2025-03-31"

        d_from_q3, d_to_q3 = AnalyticsAgent._extract_date_range("tercer trimestre 2024")
        assert d_from_q3 == "2024-07-01"
        assert d_to_q3 == "2024-09-30"

    def test_extract_relative_year(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Verifies parsing of relative year keywords against a frozen date."""
        class _FixedDate(_datetime.date):
            @classmethod
            def today(cls) -> "_FixedDate":
                return cls(2026, 3, 15)

        monkeypatch.setattr(_datetime, "date", _FixedDate)

        d_from_ly, d_to_ly = AnalyticsAgent._extract_date_range("balance del año pasado")
        assert (d_from_ly, d_to_ly) == ("2025-01-01", "2025-12-31")

        d_from_ty, d_to_ty = AnalyticsAgent._extract_date_range("ingresos de este año")
        assert (d_from_ty, d_to_ty) == ("2026-01-01", "2026-12-31")

    def test_extract_relative_month(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Verifies parsing of relative month keywords against a frozen date."""
        class _FixedDate(_datetime.date):
            @classmethod
            def today(cls) -> "_FixedDate":
                return cls(2026, 3, 15)

        monkeypatch.setattr(_datetime, "date", _FixedDate)

        d_from, d_to = AnalyticsAgent._extract_date_range("ventas de este mes")
        assert (d_from, d_to) == ("2026-03-01", "2026-03-31")

    def test_extract_month_of_this_year_and_last_month_year_boundary(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Regression: '<month> de este año' and January 'mes pasado' crossing year boundary."""
        class _FixedJanDate(_datetime.date):
            @classmethod
            def today(cls) -> "_FixedJanDate":
                return cls(2026, 1, 15)

        monkeypatch.setattr(_datetime, "date", _FixedJanDate)

        assert AnalyticsAgent._extract_date_range("diciembre de este año") == ("2026-12-01", "2026-12-31")
        assert AnalyticsAgent._extract_date_range("march of this year") == ("2026-03-01", "2026-03-31")
        assert AnalyticsAgent._extract_date_range("diciembre del año pasado") == ("2025-12-01", "2025-12-31")
        assert AnalyticsAgent._extract_date_range("ventas del mes pasado") == ("2025-12-01", "2025-12-31")

    def test_extract_no_dates_returns_none(self) -> None:
        """Verifies that non-temporal inquiries return (None, None)."""
        d_from, d_to = AnalyticsAgent._extract_date_range("balance general de productos")
        assert d_from is None
        assert d_to is None

    @pytest.mark.asyncio
    async def test_analytics_agent_temporal_context_injection(self) -> None:
        """Verifies that detected_date_range is injected into context_data when dates are present."""
        agent = AnalyticsAgent()
        req = ChatRequest(
            agent_id="analytics",
            session_id="sess_temp_01",
            message="Ingresos y ventas de diciembre de 2025 por categoría",
        )
        context = await agent.get_context_augmentation(req)
        assert context is not None
        assert "detected_date_range" in context
        assert "2025-12-01" in context
        assert "2025-12-31" in context


# ==============================================================================
# Real PortfolioAgent & Tool Helpers Coverage
# ==============================================================================

class TestPortfolioAgent:
    """Covers the real PortfolioAgent.get_context_augmentation happy and error paths."""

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


