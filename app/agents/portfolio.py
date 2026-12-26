"""Portfolio Specialized Agent implementation."""
from __future__ import annotations

import logging
from collections.abc import AsyncGenerator

from app.agents.base import BaseAgent, EventSink
from app.schemas.payload import ChatRequest, ChatResponse
from app.services.knowledge_base import KnowledgeBaseService, get_knowledge_base_service

logger = logging.getLogger("ai_gateway.agent.portfolio")

PORTFOLIO_UNAVAILABLE_CONTEXT = (
    "[Portfolio Context Status]: unavailable\n"
    "MANDATORY INSTRUCTION: Could not connect to retrieve the external portfolio information "
    "right now. Apologize politely and inform the user that you could not connect to obtain "
    "the portfolio information at this moment and ask them to try again shortly. "
    "DO NOT invent or assume biography, experience, skills, projects, or contact details."
)


class PortfolioAgent(BaseAgent):
    """Specialized AI Agent handling inquiries regarding professional CV,

    experience, technical skills, architecture projects, and contact information.
    Strictly independent of the E-Commerce and Analytics/BI domains, and
    decoupled from ``DjangoAPIService`` (``self.django_service is None``).
    """

    def __init__(
        self,
        agent_id: str = "portfolio",
        knowledge_service: KnowledgeBaseService | None = None,
    ) -> None:
        super().__init__(
            agent_id=agent_id,
            name="Portfolio & CV Agent",
            description="Answers questions regarding CV, experience, technical skills, projects, and contact information.",
            capabilities=[
                "cv_inquiry",
                "skills_overview",
                "projects_showcase",
                "architecture_consulting",
                "contact_info",
            ],
        )
        self.knowledge_base_service = knowledge_service or get_knowledge_base_service()

    async def get_system_instruction(self, request: ChatRequest) -> str:
        """Returns specialized persona and constraints for the Portfolio Agent."""
        return (
            "You are the Professional Portfolio Virtual Assistant. "
            "Your goal is to represent the developer's experience, tech stack, projects, and "
            "contact information in a professional, clear, concise, and accurate manner.\n\n"
            "Guidelines:\n"
            "1. Respond politely, well-structured, in the user's language (English by default).\n"
            "2. Base ALL factual statements about experience, skills, projects, and contact links "
            "strictly on the external `[Portfolio Profile & Projects]` context provided for this turn.\n"
            "3. DATA AVAILABILITY & ANTI-FABRICATION: If `[Portfolio Context Status]: unavailable` "
            "is present, or no portfolio context was provided, apologize clearly and state that you "
            "could not connect to retrieve the portfolio information right now. NEVER invent "
            "projects, skills, dates, or contact details.\n"
            "4. Stay strictly within the portfolio domain; do not answer e-commerce catalog or "
            "internal analytics inquiries."
        )

    async def get_context_augmentation(self, request: ChatRequest) -> str:
        """Fetches developer profile, skills, and project highlights from the external URL."""
        try:
            portfolio_context = await self.knowledge_base_service.get_portfolio_context()
            if portfolio_context:
                return f"[Portfolio Profile & Projects]:\n{portfolio_context}"
        except Exception as exc:
            logger.warning("Error loading external portfolio context: %s", exc)

        return PORTFOLIO_UNAVAILABLE_CONTEXT

    async def process(self, request: ChatRequest) -> ChatResponse:
        """Processes a chat request and returns a complete response."""
        return await self._execute_process(request)

    async def process_stream(
        self,
        request: ChatRequest,
        *,
        event_sink: EventSink | None = None,
    ) -> AsyncGenerator[str, None]:
        """Processes a chat request and yields SSE chunk tokens."""
        async for token in self._execute_process_stream(request, event_sink=event_sink):
            yield token
