"""Cross-consistency regression tests: the built-in fallback business context
(`DEFAULT_ECOMMERCE_FALLBACK_CONTEXT`) must never drift from the real, canonical
policy document at `data/ecommerce_business_context.md`.

The fallback only ever reaches a real user when the .md file is missing or
unreadable (see `KnowledgeBaseService.load_markdown_file`), but when it does fire it
must tell the customer the SAME business facts the live document does. A previous
version of the fallback invented a "digital delivery, 14-day money-back refund"
story that directly contradicted the real physical-shipping / all-sales-final
policy -- these tests exist so a future edit to one source without the other fails
here instead of silently drifting again.
"""
from pathlib import Path
import pytest
from app.services.knowledge_base import DEFAULT_ECOMMERCE_FALLBACK_CONTEXT, KnowledgeBaseService

REAL_POLICY_PATH = Path(__file__).resolve().parent.parent / "data" / "ecommerce_business_context.md"


@pytest.fixture(scope="module")
def real_policy_text() -> str:
    """Loads the real, canonical business policy Markdown from disk."""
    assert REAL_POLICY_PATH.is_file(), (
        f"{REAL_POLICY_PATH} must exist for this cross-consistency check to mean anything."
    )
    return REAL_POLICY_PATH.read_text(encoding="utf-8")


class TestFallbackMirrorsRealPolicy:
    """Asserts the fallback context and the real .md file agree on load-bearing facts."""

    def test_both_sources_quote_the_same_flat_shipping_rates(self, real_policy_text: str) -> None:
        """The domestic and international flat shipping rates must match exactly."""
        for figure in ("$500", "$2,500"):
            assert figure in real_policy_text, f"Real policy doc no longer quotes {figure}."
            assert figure in DEFAULT_ECOMMERCE_FALLBACK_CONTEXT, (
                f"Fallback context is missing shipping figure {figure} present in the real policy doc."
            )

    def test_both_sources_describe_physical_not_digital_shipping(self, real_policy_text: str) -> None:
        """Neither source may describe instant digital delivery -- shipping is physical."""
        for source_name, text in (("real policy doc", real_policy_text), ("fallback context", DEFAULT_ECOMMERCE_FALLBACK_CONTEXT)):
            lowered = text.lower()
            assert "digital delivery" not in lowered, f"{source_name} wrongly describes digital delivery."
            assert "immediate email delivery" not in lowered, f"{source_name} wrongly describes instant email delivery."

    def test_both_sources_assert_all_sales_are_final(self, real_policy_text: str) -> None:
        """Both sources must assert the real no-refund / final-sale policy verbatim."""
        assert "All sales are final" in real_policy_text
        assert "All sales are final" in DEFAULT_ECOMMERCE_FALLBACK_CONTEXT

    def test_neither_source_promises_a_refund(self, real_policy_text: str) -> None:
        """Neither source may promise refunds, money-back guarantees, or returns."""
        for source_name, text in (("real policy doc", real_policy_text), ("fallback context", DEFAULT_ECOMMERCE_FALLBACK_CONTEXT)):
            lowered = text.lower()
            assert "money-back" not in lowered, f"{source_name} wrongly promises a money-back guarantee."
            assert "100% refund" not in lowered, f"{source_name} wrongly promises a 100% refund."

    @pytest.mark.asyncio
    async def test_fallback_context_is_served_verbatim_when_file_is_missing(self) -> None:
        """`KnowledgeBaseService` must hand back exactly `DEFAULT_ECOMMERCE_FALLBACK_CONTEXT`
        (the mirror asserted above) when the real file cannot be found."""
        service = KnowledgeBaseService(default_ecommerce_path="data/does_not_exist_9999.md")
        content = await service.get_ecommerce_context()
        assert content == DEFAULT_ECOMMERCE_FALLBACK_CONTEXT


class TestKnowledgeBaseCachingAndFallback:
    """Covers TTL cache hits, reloads after expiry, and stale-cache fallback on deletion."""

    @pytest.mark.asyncio
    async def test_cache_reloads_after_ttl_expires(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        now = 1000.0
        monkeypatch.setattr("app.services.knowledge_base.time.time", lambda: now)

        policy = tmp_path / "policy.md"
        policy.write_text("Policy v1", encoding="utf-8")
        service = KnowledgeBaseService(default_ecommerce_path=str(policy))

        assert await service.get_ecommerce_context() == "Policy v1"

        policy.write_text("Policy v2", encoding="utf-8")
        now += 5.0
        assert await service.get_ecommerce_context() == "Policy v1"

        now += 6.0
        assert await service.get_ecommerce_context() == "Policy v2"

    @pytest.mark.asyncio
    async def test_serves_stale_cache_when_file_disappears_after_ttl(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        now = 2000.0
        monkeypatch.setattr("app.services.knowledge_base.time.time", lambda: now)

        policy = tmp_path / "policy.md"
        policy.write_text("Cached policy v1", encoding="utf-8")
        service = KnowledgeBaseService(default_ecommerce_path=str(policy))

        assert await service.get_ecommerce_context() == "Cached policy v1"

        policy.unlink()
        now += 11.0
        assert await service.get_ecommerce_context() == "Cached policy v1"
