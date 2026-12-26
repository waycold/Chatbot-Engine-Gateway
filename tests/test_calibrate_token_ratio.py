"""Offline unit tests for scripts/calibrate_token_ratio.py."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any
import pytest

from scripts import calibrate_token_ratio as cal


class TestLoadSamples:
    """Covers JSON fixture, JSONL, plain-text, and missing-file loading."""

    def test_loads_fixture_json_items(self, tmp_path: Path) -> None:
        path = tmp_path / "fixture.json"
        path.write_text(
            json.dumps({
                "items": [
                    {"title": "Sony WH-1000XM5 Headphones", "category": "Audio", "description": "Wireless ANC"},
                    {"title": "Logitech MX Master 3S", "category": "Accessories", "description": "Wireless mouse"},
                ]
            }),
            encoding="utf-8",
        )
        samples = cal.load_samples(str(path), limit=1)
        assert len(samples) == 1
        assert "Sony WH-1000XM5 Headphones" in samples[0]
        assert "Category: Audio" in samples[0]

    def test_loads_jsonl_and_plain_text(self, tmp_path: Path) -> None:
        jsonl = tmp_path / "items.jsonl"
        jsonl.write_text(
            '{"title": "Item 1", "description": "Desc 1"}\n'
            '{"title": "Item 2", "description": "Desc 2"}\n',
            encoding="utf-8",
        )
        assert len(cal.load_samples(str(jsonl), limit=10)) == 2

        plain = tmp_path / "lines.txt"
        plain.write_text("\nprimera línea\n\nsegunda línea\n", encoding="utf-8")
        assert cal.load_samples(str(plain), limit=10) == ["primera línea", "segunda línea"]

    def test_missing_file_raises_file_not_found(self, tmp_path: Path) -> None:
        with pytest.raises(FileNotFoundError):
            cal.load_samples(str(tmp_path / "does_not_exist.json"), limit=5)


class TestPercentileAndApiKey:
    """Covers percentile interpolation and API key placeholder rejection."""

    def test_percentile_linear_interpolation(self) -> None:
        values = [1.0, 2.0, 3.0, 4.0, 5.0]
        assert cal.percentile(values, 0.0) == pytest.approx(1.0)
        assert cal.percentile(values, 0.10) == pytest.approx(1.4)
        assert cal.percentile(values, 0.50) == pytest.approx(3.0)
        assert cal.percentile(values, 1.0) == pytest.approx(5.0)
        assert cal.percentile([42.0], 0.10) == pytest.approx(42.0)

    @pytest.mark.parametrize(
        "raw_key,expected",
        [
            ("test-mock-gemini-key-12345", ""),
            ("your-google-ai-studio-api-key-here", ""),
            ("", ""),
            ('  "AIzaRealCalibrationKey"  ', "AIzaRealCalibrationKey"),
        ],
    )
    def test_resolve_api_key(
        self, monkeypatch: pytest.MonkeyPatch, raw_key: str, expected: str,
    ) -> None:
        for var in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "GEMINI_KEY", "GOOGLE_GENAI_API_KEY"):
            monkeypatch.delenv(var, raising=False)
        monkeypatch.setenv("GEMINI_API_KEY", raw_key)
        assert cal.resolve_api_key() == expected


class TestMainCli:
    """Covers main() exit codes and recommendation output with mocked tokenizer."""

    def test_main_returns_2_without_real_api_key(self, monkeypatch: pytest.MonkeyPatch) -> None:
        for var in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "GEMINI_KEY", "GOOGLE_GENAI_API_KEY"):
            monkeypatch.delenv(var, raising=False)
        monkeypatch.setattr(cal, "GENAI_AVAILABLE", True)
        assert cal.main([]) == 2

    def test_main_returns_0_and_prints_recommendation(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        sample_file = tmp_path / "samples.txt"
        sample_file.write_text("a" * 20 + "\n" + "b" * 30 + "\n", encoding="utf-8")

        class _FakeModels:
            def count_tokens(self, model: str, contents: str) -> Any:
                return SimpleNamespace(total_tokens=10)

        class _FakeClient:
            def __init__(self, api_key: str) -> None:
                self.models = _FakeModels()

        monkeypatch.setenv("GEMINI_API_KEY", "AIzaRealCalibrationKey")
        monkeypatch.setattr(cal, "GENAI_AVAILABLE", True)
        monkeypatch.setattr(cal, "genai", SimpleNamespace(Client=_FakeClient))

        code = cal.main(["--file", str(sample_file), "--limit", "5"])
        assert code == 0
        out = capsys.readouterr().out
        assert "Recommendation: EMBEDDING_FALLBACK_MAX_CHARS =" in out
        # ratios = [2.0, 3.0] -> p10 = 2.1 -> floor(2048 * 2.1) = 4300
        assert "4300" in out
