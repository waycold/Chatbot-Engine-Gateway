"""Tests for the production-readiness fail-fast validation on `app.core.config.Settings`.

A forgotten dashboard variable in a real production deploy must never start
"successfully" and then fail silently on the first real request. These tests
construct `Settings` directly (never mutating the shared `settings` singleton other
tests rely on) with `_env_file=None` so the developer's real local `.env` cannot leak
into the assertions, and pass every field the validator inspects explicitly so the
ambient test-environment variables pinned in `tests/conftest.py` cannot leak in either.
"""
from typing import Any
import pytest
from pydantic import ValidationError
from app.core.config import Settings


def _production_kwargs(**overrides: Any) -> dict[str, Any]:
    """A complete, valid production-shaped kwargs set; override individual fields to
    exercise one broken field at a time."""
    kwargs: dict[str, Any] = dict(
        ENVIRONMENT="production",
        DEBUG=False,
        GEMINI_API_KEY="real-production-gemini-key",
        DJANGO_BACKEND_URL="https://django.internal.example.com",
        REDIS_URL="redis://prod-redis.internal.example.com:6379/0",
        BACKEND_CORS_ORIGINS=["https://app.example.com"],
        INTERNAL_API_SECRET="a-real-production-internal-secret",
    )
    kwargs.update(overrides)
    return kwargs


class TestProductionReadinessValidation:
    """`Settings` must refuse to construct when ENVIRONMENT="production" carries an
    empty/localhost placeholder for a field the running app actually depends on."""

    def test_production_with_complete_config_constructs_fine(self) -> None:
        """A fully-configured production environment must NOT raise."""
        settings = Settings(_env_file=None, **_production_kwargs())
        assert settings.ENVIRONMENT == "production"
        assert settings.GEMINI_API_KEY == "real-production-gemini-key"

    def test_production_missing_gemini_api_key_raises(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """An empty GEMINI_API_KEY in production must fail fast, not start silently broken."""
        # Belt-and-suspenders: GEMINI_API_KEY's own field_validator falls back to these
        # alternate env var names when the primary value is empty, so they must be
        # absent too or a developer machine that happens to export one of them (e.g.
        # for gcloud/Vertex tooling) would produce a false negative here.
        for alt_var in ("GOOGLE_API_KEY", "GEMINI_KEY", "GOOGLE_GENAI_API_KEY"):
            monkeypatch.delenv(alt_var, raising=False)

        with pytest.raises(ValidationError) as exc_info:
            Settings(_env_file=None, **_production_kwargs(GEMINI_API_KEY=""))
        assert "GEMINI_API_KEY" in str(exc_info.value)

    def test_production_default_django_backend_url_raises(self) -> None:
        """Leaving DJANGO_BACKEND_URL at its localhost default in production must fail fast."""
        with pytest.raises(ValidationError) as exc_info:
            Settings(_env_file=None, **_production_kwargs(DJANGO_BACKEND_URL="http://localhost:8000"))
        assert "DJANGO_BACKEND_URL" in str(exc_info.value)

    def test_production_empty_django_backend_url_raises(self) -> None:
        """An explicitly empty DJANGO_BACKEND_URL in production must fail fast."""
        with pytest.raises(ValidationError) as exc_info:
            Settings(_env_file=None, **_production_kwargs(DJANGO_BACKEND_URL=""))
        assert "DJANGO_BACKEND_URL" in str(exc_info.value)

    def test_production_default_redis_url_raises(self) -> None:
        """Leaving REDIS_URL at its localhost default in production must fail fast."""
        with pytest.raises(ValidationError) as exc_info:
            Settings(_env_file=None, **_production_kwargs(REDIS_URL="redis://localhost:6379/0"))
        assert "REDIS_URL" in str(exc_info.value)

    def test_production_loopback_ip_form_of_django_backend_url_raises(self) -> None:
        """The `127.0.0.1` form of the dev default -- the exact value this repo's own
        `.env` ships for local dev -- must be caught too, not just the literal
        `localhost` default string. (Found by an adversarial review of the first
        version of this validator, which only did string-equality against the field's
        one literal default and silently accepted this equally-broken value.)"""
        with pytest.raises(ValidationError) as exc_info:
            Settings(_env_file=None, **_production_kwargs(DJANGO_BACKEND_URL="http://127.0.0.1:8000"))
        assert "DJANGO_BACKEND_URL" in str(exc_info.value)

    def test_production_loopback_ip_form_of_redis_url_raises(self) -> None:
        """Same loopback-host check for REDIS_URL's `127.0.0.1` form."""
        with pytest.raises(ValidationError) as exc_info:
            Settings(_env_file=None, **_production_kwargs(REDIS_URL="redis://127.0.0.1:6379/0"))
        assert "REDIS_URL" in str(exc_info.value)

    def test_production_empty_cors_origins_raises(self) -> None:
        """An empty BACKEND_CORS_ORIGINS list in production must fail fast."""
        with pytest.raises(ValidationError) as exc_info:
            Settings(_env_file=None, **_production_kwargs(BACKEND_CORS_ORIGINS=[]))
        assert "BACKEND_CORS_ORIGINS" in str(exc_info.value)

    def test_production_cors_origins_left_at_localhost_default_raises(self) -> None:
        """Simply never setting BACKEND_CORS_ORIGINS in production leaves it at its
        own non-empty localhost-only Field default -- the original validator only
        checked for a literal empty list and silently missed this. (Found by the same
        adversarial review as the DJANGO_BACKEND_URL/REDIS_URL loopback-IP gaps above.)"""
        localhost_default = Settings.model_fields["BACKEND_CORS_ORIGINS"].default_factory()
        with pytest.raises(ValidationError) as exc_info:
            Settings(_env_file=None, **_production_kwargs(BACKEND_CORS_ORIGINS=localhost_default))
        assert "BACKEND_CORS_ORIGINS" in str(exc_info.value)

    def test_production_reports_every_broken_field_at_once(self) -> None:
        """Multiple simultaneous misconfigurations should all surface in one error,
        so an operator does not have to fix-and-redeploy one field at a time."""
        with pytest.raises(ValidationError) as exc_info:
            Settings(
                _env_file=None,
                **_production_kwargs(
                    GEMINI_API_KEY="",
                    DJANGO_BACKEND_URL="http://localhost:8000",
                    REDIS_URL="redis://localhost:6379/0",
                    BACKEND_CORS_ORIGINS=[],
                ),
            )
        message = str(exc_info.value)
        for expected in ("GEMINI_API_KEY", "DJANGO_BACKEND_URL", "REDIS_URL", "BACKEND_CORS_ORIGINS"):
            assert expected in message


class TestNonProductionEnvironmentsUnaffected:
    """Development/staging/test must keep working exactly as today, defaults and all."""

    def test_development_with_bare_defaults_constructs_fine(self) -> None:
        # DJANGO_BACKEND_URL/REDIS_URL are passed explicitly at their bare field
        # defaults (rather than left unset) so this test is not at the mercy of the
        # ambient DJANGO_BACKEND_URL/REDIS_URL env vars tests/conftest.py pins for the
        # rest of the suite -- the point here is that a literal localhost default is
        # fine outside production, which those pinned test values would not exercise.
        settings = Settings(
            _env_file=None,
            ENVIRONMENT="development",
            GEMINI_API_KEY="",
            DJANGO_BACKEND_URL=Settings.model_fields["DJANGO_BACKEND_URL"].default,
            REDIS_URL=Settings.model_fields["REDIS_URL"].default,
            BACKEND_CORS_ORIGINS=[],
            INTERNAL_API_SECRET="dev-secret",
        )
        assert settings.ENVIRONMENT == "development"
        assert settings.DJANGO_BACKEND_URL == "http://localhost:8000"
        assert settings.REDIS_URL == "redis://localhost:6379/0"

    def test_staging_with_bare_defaults_constructs_fine(self) -> None:
        settings = Settings(
            _env_file=None,
            ENVIRONMENT="staging",
            GEMINI_API_KEY="",
            INTERNAL_API_SECRET="staging-secret",
        )
        assert settings.ENVIRONMENT == "staging"

    def test_test_environment_with_bare_defaults_constructs_fine(self) -> None:
        settings = Settings(
            _env_file=None,
            ENVIRONMENT="testing",
            GEMINI_API_KEY="",
            INTERNAL_API_SECRET="test-secret",
        )
        assert settings.ENVIRONMENT == "testing"

    def test_live_test_suite_settings_singleton_is_itself_valid(self) -> None:
        """The actual `settings` singleton this whole suite runs against must already
        satisfy its own validator -- proves the new validator did not accidentally
        start rejecting the pinned test configuration in tests/conftest.py."""
        from app.core.config import settings

        assert settings.ENVIRONMENT == "testing"
        # Constructing it again from the pinned test env vars must not raise.
        Settings()
