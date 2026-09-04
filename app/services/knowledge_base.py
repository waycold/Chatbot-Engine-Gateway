"""Knowledge Base service for loading, caching and managing Markdown business context."""
import asyncio
import logging
from pathlib import Path
import time
from typing import Any, Optional
from app.core.config import settings

logger = logging.getLogger("ai_gateway.knowledge_base")

# NOTE: this fallback is a condensed MIRROR of the canonical, "live" policy document
# at `data/ecommerce_business_context.md` (path from `settings.ECOMMERCE_CONTEXT_PATH`).
# It fires only when that file is missing/unreadable (see `load_markdown_file` below),
# so it must never invent a different business reality of its own -- doing so once
# already caused a real drift (a fabricated "digital delivery, 14-day refund" story
# that contradicted the real physical-shipping, all-sales-final policy). Any edit to
# the shipping figures or the refund stance in the real .md file must be mirrored here
# too; `tests/test_knowledge_base.py` cross-checks both sources on the load-bearing
# facts specifically so a future one-sided edit fails a test instead of drifting again.
DEFAULT_ECOMMERCE_FALLBACK_CONTEXT = """# Business Information and Policies (Fallback)

- **Store Name:** AI Solutions & E-Commerce Store
- **Products:** Cloud Services, FastAPI and Microservices Courses, LLM Modules, and Architecture Consulting.
- **Shipping & Delivery:** Physical shipping with flat rates: $500 domestic, $2,500 international. Dispatch in 24-48 business hours; domestic transit 3-7 business days, international 10-20 business days.
- **Cancellations, Returns & Refunds:** All sales are final. We do not accept returns, exchanges, order cancellations, or refund requests once an order is placed.
- **Payment Methods:** Credit/debit cards, bank wire/transfer, and cash/cash on delivery (COD).
- **Support:** This virtual assistant is the sole and primary support channel; there is no live human support desk.
"""


class KnowledgeBaseService:
    """Asynchronous service for loading, caching, and managing Markdown-based business context.

    Features timestamp-aware in-memory caching to avoid redundant disk I/O while automatically
    reflecting edits made to the .md files without restarting the server.
    """

    def __init__(self, default_ecommerce_path: Optional[str] = None) -> None:
        self.ecommerce_path = default_ecommerce_path or settings.ECOMMERCE_CONTEXT_PATH
        # Cache structure: {file_path_str: {"content": str, "mtime": float, "last_checked": float}}
        self._cache: dict[str, dict[str, Any]] = {}
        self._cache_ttl_seconds: float = 10.0  # Check mtime at most every 10s

    def _resolve_path(self, target_path_str: str) -> Path:
        """Resolves target path trying relative to cwd, project root, and /app."""
        p = Path(target_path_str)
        if p.is_file():
            return p.resolve()

        if not p.is_absolute():
            # 1. Check relative to current working directory
            cwd_candidate = (Path.cwd() / target_path_str).resolve()
            if cwd_candidate.is_file():
                return cwd_candidate

            # 2. Check relative to repository root (parent of app directory)
            repo_root = Path(__file__).resolve().parent.parent.parent
            repo_candidate = (repo_root / target_path_str).resolve()
            if repo_candidate.is_file():
                return repo_candidate

            # 3. Check inside Docker container working directory /app
            docker_candidate = Path("/app") / target_path_str
            if docker_candidate.is_file():
                return docker_candidate.resolve()

        return p

    def _sync_read_file(self, target_path_str: str) -> tuple[Optional[str], float, Path]:
        """Synchronous helper executed in threadpool to read file and mtime."""
        resolved_path = self._resolve_path(target_path_str)
        if not resolved_path.is_file():
            return None, 0.0, resolved_path
        try:
            mtime = resolved_path.stat().st_mtime
            content = resolved_path.read_text(encoding="utf-8").strip()
            return content, mtime, resolved_path
        except Exception as exc:
            logger.warning("Error reading knowledge file at %s: %s", resolved_path, exc)
            return None, 0.0, resolved_path

    async def load_markdown_file(self, file_path: Optional[str] = None) -> str:
        """Asynchronously loads a Markdown file with mtime-aware in-memory caching.

        Args:
            file_path: Relative or absolute path to the Markdown file.

        Returns:
            The file content as string, or fallback context if file is missing/empty.
        """
        target_path_str = file_path or self.ecommerce_path
        now = time.time()
        cached = self._cache.get(target_path_str)

        # Check if cache is still fresh within TTL window
        if cached and (now - cached.get("last_checked", 0.0)) < self._cache_ttl_seconds:
            return str(cached["content"])

        # Run non-blocking file read in threadpool
        content, mtime, resolved_path = await asyncio.to_thread(self._sync_read_file, target_path_str)

        if content:
            self._cache[target_path_str] = {
                "content": content,
                "mtime": mtime,
                "last_checked": now,
            }
            logger.info("Loaded knowledge base from '%s' (%d bytes)", resolved_path, len(content))
            return content

        # If cached version exists but disk read failed momentarily, return cached
        if cached:
            return str(cached["content"])

        logger.warning(
            "Knowledge base file not found or empty at '%s' (resolved as '%s'). Using built-in fallback.",
            target_path_str, resolved_path
        )
        return DEFAULT_ECOMMERCE_FALLBACK_CONTEXT

    async def get_ecommerce_context(self) -> str:
        """Retrieves the business context Markdown for the EcommerceAgent."""
        return await self.load_markdown_file(self.ecommerce_path)

    def clear_cache(self) -> None:
        """Clears all cached knowledge base files."""
        self._cache.clear()


# Global singleton instance
_knowledge_base_service: Optional[KnowledgeBaseService] = None


def get_knowledge_base_service() -> KnowledgeBaseService:
    """Returns the singleton instance of KnowledgeBaseService."""
    global _knowledge_base_service
    if _knowledge_base_service is None:
        _knowledge_base_service = KnowledgeBaseService()
    return _knowledge_base_service
