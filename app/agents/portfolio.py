"""Portfolio Specialized Agent implementation."""
import json
import logging
from typing import AsyncGenerator, Optional
from app.agents.base import BaseAgent
from app.schemas.payload import ChatRequest, ChatResponse

logger = logging.getLogger("ai_gateway.agent.portfolio")


class PortfolioAgent(BaseAgent):
    """Specialized AI Agent handling inquiries regarding professional CV,

    experience, technical skills, architecture projects, and contact information.
    """

    def __init__(self, agent_id: str = "portfolio") -> None:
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

    async def get_system_instruction(self, request: ChatRequest) -> str:
        """Returns specialized persona and constraints for the Portfolio Agent."""
        return (
            "You are the Professional Portfolio Virtual Assistant for Facundo, a Senior Fullstack & AI Engineer. "
            "Your goal is to represent his experience, tech stack, and projects in a professional, "
            "clear, concise, and compelling manner.\n\n"
            "Guidelines:\n"
            "1. Respond politely, well-structured, primarily in English (or matching the user's language).\n"
            "2. Highlight expertise in distributed backend architectures with Python, FastAPI, Django, "
            "Multi-Agent Systems with Google GenAI, Redis, and React/TypeScript.\n"
            "3. When asked about projects, emphasize relevant technical details like decoupling, "
            "SSE streaming, microservices, and scalability.\n"
            "4. Be honest: if asked for details not found in the provided context, "
            "politely invite the user to reach out via direct contact."
        )

    async def get_context_augmentation(self, request: ChatRequest) -> Optional[str]:
        """Fetches up-to-date developer profile, skills and project highlights."""
        try:
            profile_data = await self.django_service.get_portfolio_data()
            return f"Portfolio Profile Data:\n{json.dumps(profile_data, ensure_ascii=False, indent=2)}"
        except Exception as exc:
            logger.warning("Error fetching portfolio context: %s", exc)
            return None

    async def process(self, request: ChatRequest) -> ChatResponse:
        """Processes a chat request and returns a complete response."""
        return await self._execute_process(request)

    async def process_stream(self, request: ChatRequest) -> AsyncGenerator[str, None]:
        """Processes a chat request and yields SSE chunk tokens."""
        async for token in self._execute_process_stream(request):
            yield token
