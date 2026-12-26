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
from app.core.config import Settings
from pydantic import ValidationError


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

    @pytest.mark.parametrize(
        "overrides,expected_field",
        [
            ({"DJANGO_BACKEND_URL": "http://localhost:8000"}, "DJANGO_BACKEND_URL"),
            ({"DJANGO_BACKEND_URL": ""}, "DJANGO_BACKEND_URL"),
            ({"DJANGO_BACKEND_URL": "http://127.0.0.1:8000"}, "DJANGO_BACKEND_URL"),
            ({"DJANGO_BACKEND_URL": "http://[::1]:8000"}, "DJANGO_BACKEND_URL"),
            ({"REDIS_URL": "redis://localhost:6379/0"}, "REDIS_URL"),
            ({"REDIS_URL": "redis://127.0.0.1:6379/0"}, "REDIS_URL"),
            ({"BACKEND_CORS_ORIGINS": []}, "BACKEND_CORS_ORIGINS"),
            (
                {"BACKEND_CORS_ORIGINS": Settings.model_fields["BACKEND_CORS_ORIGINS"].default_factory()},
                "BACKEND_CORS_ORIGINS",
            ),
        ],
        ids=[
            "django-localhost",
            "django-empty",
            "django-loopback-ip",
            "django-loopback-ipv6",
            "redis-localhost",
            "redis-loopback-ip",
            "cors-empty",
            "cors-localhost-default",
        ],
    )
    def test_production_rejects_invalid_or_loopback_field(
        self, overrides: dict[str, Any], expected_field: str,
    ) -> None:
        """Production must fail fast on empty or loopback-only values for required services."""
        with pytest.raises(ValidationError) as exc_info:
            Settings(_env_file=None, **_production_kwargs(**overrides))
        assert expected_field in str(exc_info.value)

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

    @pytest.mark.parametrize("environment", ["development", "staging", "testing"])
    def test_non_production_with_bare_defaults_constructs_fine(self, environment: str) -> None:
        # DJANGO_BACKEND_URL/REDIS_URL are passed explicitly at their bare field
        # defaults (rather than left unset) so this test is not at the mercy of the
        # ambient env vars pinned in tests/conftest.py.
        settings = Settings(
            _env_file=None,
            ENVIRONMENT=environment,
            GEMINI_API_KEY="",
            DJANGO_BACKEND_URL=Settings.model_fields["DJANGO_BACKEND_URL"].default,
            REDIS_URL=Settings.model_fields["REDIS_URL"].default,
            BACKEND_CORS_ORIGINS=[],
            INTERNAL_API_SECRET=f"{environment}-secret",
        )
        assert settings.ENVIRONMENT == environment
        assert settings.DJANGO_BACKEND_URL == "http://localhost:8000"
        assert settings.REDIS_URL == "redis://localhost:6379/0"

    def test_live_test_suite_settings_singleton_is_itself_valid(self) -> None:
        """The actual `settings` singleton this whole suite runs against must already
        satisfy its own validator -- proves the new validator did not accidentally
        start rejecting the pinned test configuration in tests/conftest.py."""
        from app.core.config import settings

        assert settings.ENVIRONMENT == "testing"
        rebuilt = Settings(_env_file=None)
        assert rebuilt.ENVIRONMENT == "testing"


class TestConfigParsersAndDefaults:
    """Covers CORS assembly, GEMINI_API_KEY normalization, and ENABLE_MOCK_FALLBACK default."""

    @pytest.mark.parametrize(
        "raw,expected",
        [
            ('["https://a.com/"]', ["https://a.com"]),
            ("https://a.com/, https://b.com", ["https://a.com", "https://b.com"]),
            ("[bad", ["[bad"]),
            (None, []),
        ],
        ids=["json-list", "csv", "malformed-json", "none"],
    )
    def test_assemble_cors_origins(self, raw: Any, expected: list[str]) -> None:
        assert Settings.assemble_cors_origins(raw) == expected

    def test_clean_gemini_api_key_strips_quotes_and_falls_back(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        assert Settings.clean_gemini_api_key('  "AIza-test"  ') == "AIza-test"

        monkeypatch.setenv("GOOGLE_API_KEY", "AIza-from-google-env")
        for alt in ("GEMINI_KEY", "GOOGLE_GENAI_API_KEY"):
            monkeypatch.delenv(alt, raising=False)
        assert Settings.clean_gemini_api_key("") == "AIza-from-google-env"

    def test_default_enable_mock_fallback(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """ENABLE_MOCK_FALLBACK must default to False in every environment so hardcoded
        mock data never leaks into runtime responses unless explicitly enabled."""
        monkeypatch.delenv("ENABLE_MOCK_FALLBACK", raising=False)

        prod = Settings(_env_file=None, **_production_kwargs())
        assert prod.ENABLE_MOCK_FALLBACK is False

        dev = Settings(_env_file=None, **_production_kwargs(ENVIRONMENT="development"))
        assert dev.ENABLE_MOCK_FALLBACK is False

        explicit_override = Settings(_env_file=None, **_production_kwargs(ENABLE_MOCK_FALLBACK=True))
        assert explicit_override.ENABLE_MOCK_FALLBACK is True
