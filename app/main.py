"""Main FastAPI application entrypoint for AI Agent Gateway."""
import hashlib
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncGenerator

from fastapi import FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded

from app.agents.dispatcher import get_agent_dispatcher
from app.api.v1.chat import router as chat_router
from app.api.v1.internal_embeddings import router as internal_embeddings_router
from app.api.v1.internal_search import router as internal_search_router
from app.core.config import settings
from app.core.rate_limit import limiter
from app.schemas.payload import HealthResponse
from app.services.django_api import get_django_api_service
from app.services.knowledge_base import get_knowledge_base_service
from app.services.llm_client import get_llm_service
from app.services.memory import get_memory_service

# Configure root application logging
logging.basicConfig(
    level=logging.DEBUG if settings.DEBUG else logging.INFO,
    format="%(asctime)s [%(levelname)s] [%(name)s] %(message)s",
)
logger = logging.getLogger("ai_gateway.main")

WIDGET_BUNDLE_PATH = Path(__file__).resolve().parent.parent / "frontend" / "chat-widget.js"


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """Lifespan context manager for application startup and shutdown events."""
    logger.info("Initializing %s v%s in %s mode...", settings.PROJECT_NAME, settings.VERSION, settings.ENVIRONMENT)

    # Startup 1: Connect to Redis Session Memory
    memory_service = get_memory_service()
    await memory_service.init_pool()

    # Startup 2: Start Django HTTP Client
    django_service = get_django_api_service()
    await django_service.start()

    # Startup 3: Initialize LLM Service and Multi-Agent Dispatcher
    get_llm_service()
    get_agent_dispatcher()
    logger.info("Multi-Agent Gateway startup sequence completed successfully.")

    yield

    # Shutdown sequence
    logger.info("Initiating graceful shutdown...")
    await memory_service.close()
    await django_service.close()
    await get_knowledge_base_service().close()
    logger.info("All Gateway connections closed cleanly.")


def create_application() -> FastAPI:
    """Factory function to configure and instantiate the FastAPI application."""
    application = FastAPI(
        title=settings.PROJECT_NAME,
        version=settings.VERSION,
        description="AI Agent Gateway microservice for Multi-Agent routing and LLM streaming.",
        debug=settings.DEBUG,
        lifespan=lifespan,
    )

    # Configure CORS Middleware
    if settings.BACKEND_CORS_ORIGINS:
        application.add_middleware(
            CORSMiddleware,
            allow_origins=settings.BACKEND_CORS_ORIGINS,
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
            max_age=86400,
        )

    # Rate limiting (POST /chat, POST /chat/stream -- see app/core/rate_limit.py).
    # `limiter` is a module-level singleton because the `@limiter.limit(...)`
    # decorators in app/api/v1/chat.py bind to it at import time, well before this
    # factory ever runs -- constructing a new Limiter here would not be the object
    # those decorators reference. This wiring only needs to (a) expose it via
    # `app.state.limiter`, which slowapi's own exception handler reads to attach
    # X-RateLimit-* headers to the 429 response, and (b) translate the
    # RateLimitExceeded it raises into that response.
    application.state.limiter = limiter
    application.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

    # Register API Routers
    application.include_router(chat_router, prefix=settings.API_V1_STR)
    application.include_router(internal_embeddings_router, prefix=settings.API_V1_STR)
    application.include_router(internal_search_router, prefix=settings.API_V1_STR)

    # --- Keep-Alive & Health Check Endpoints ---
    @application.get(
        "/health",
        response_model=HealthResponse,
        status_code=status.HTTP_200_OK,
        tags=["Health & Monitoring"],
        summary="Ultralight Service Health Check",
        description="Returns immediate 200 OK without blocking external dependencies (ideal for Render keep-alive pings).",
    )
    async def health_check() -> HealthResponse:
        return HealthResponse(
            status="ok",
            app_name=settings.PROJECT_NAME,
            environment=settings.ENVIRONMENT,
            version=settings.VERSION,
        )

    @application.get(
        "/ping",
        status_code=status.HTTP_200_OK,
        tags=["Health & Monitoring"],
        summary="Keep-Alive Ping Endpoint",
        description="Ultra-fast ping endpoint returning 'pong' to prevent server idle spin-down.",
    )
    async def ping() -> dict[str, str]:
        return {"ping": "pong"}

    @application.get(
        "/health/details",
        response_model=HealthResponse,
        status_code=status.HTTP_200_OK,
        tags=["Health & Monitoring"],
        summary="Detailed Health Check",
        description=(
            "Verifies operational status of downstream dependencies (Redis, Django backend, "
            "and Gemini credential configuration). Intended for human/monitoring consumption "
            "(e.g. the keep-alive workflow's Step Summary), not as Render's own "
            "healthCheckPath -- see render.yaml for that reasoning."
        ),
    )
    async def health_details() -> HealthResponse:
        memory_service = get_memory_service()
        django_service = get_django_api_service()

        redis_ok = await memory_service.health_check()
        django_ok = await django_service.health_check()
        # Configuration-presence check only -- never spend a real Gemini API call on a
        # health check.
        gemini_ok = bool(settings.GEMINI_API_KEY)

        # AND, not OR: any one dependency being down (or Gemini being unconfigured) is a
        # real degradation, not something masked by another dependency happening to be up.
        overall_status = "ok" if (redis_ok and django_ok and gemini_ok) else "degraded"

        return HealthResponse(
            status=overall_status,
            app_name=settings.PROJECT_NAME,
            environment=settings.ENVIRONMENT,
            version=settings.VERSION,
            redis_healthy=redis_ok,
            django_healthy=django_ok,
            gemini_configured=gemini_ok,
        )

    @application.get(
        "/widget/chat-widget.js",
        status_code=status.HTTP_200_OK,
        tags=["Widget"],
        summary="Serve Drop-in Shadow DOM Chat Widget",
        description=(
            "Serves the self-contained frontend/chat-widget.js bundle (marked + DOMPurify) "
            "with ETag revalidation and short-lived caching so downstream hosts stay in sync "
            "with Gateway deploys without manual file copying."
        ),
        response_model=None,
    )
    async def serve_chat_widget(request: Request) -> Response:
        if not WIDGET_BUNDLE_PATH.is_file():
            return JSONResponse(
                status_code=status.HTTP_404_NOT_FOUND,
                content={"detail": "Widget bundle not found."},
            )
        digest = hashlib.sha256(WIDGET_BUNDLE_PATH.read_bytes()).hexdigest()[:16]
        etag = f'"{digest}"'
        headers = {
            "Cache-Control": "public, max-age=300, must-revalidate",
            "ETag": etag,
            "X-Content-Type-Options": "nosniff",
        }
        if_none_match = request.headers.get("if-none-match", "")
        if if_none_match:
            candidates = [tag.strip().removeprefix("W/") for tag in if_none_match.split(",")]
            if "*" in candidates or etag in candidates:
                return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers=headers)
        return FileResponse(
            path=WIDGET_BUNDLE_PATH,
            media_type="application/javascript; charset=utf-8",
            headers=headers,
        )

    @application.get(
        "/",
        status_code=status.HTTP_200_OK,
        tags=["Root"],
        summary="Gateway Root Information",
    )
    async def root() -> dict[str, str]:
        return {
            "name": settings.PROJECT_NAME,
            "version": settings.VERSION,
            "docs_url": "/docs",
            "health_url": "/health",
            "chat_stream_url": f"{settings.API_V1_STR}/chat/stream",
            "chat_url": f"{settings.API_V1_STR}/chat",
        }

    return application


app: FastAPI = create_application()
