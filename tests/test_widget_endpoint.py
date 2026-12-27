"""Tests for the hosted GET /widget/chat-widget.js endpoint."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import app.main as main_module
import pytest
from fastapi.testclient import TestClient

WIDGET_FILE = Path(__file__).resolve().parent.parent / "frontend" / "chat-widget.js"


class TestWidgetEndpoint:
    """Validates HTTP serving, caching, ETag revalidation, and missing-file handling."""

    def test_serves_widget_bundle_with_headers(self) -> None:
        client = TestClient(main_module.app)
        response = client.get("/widget/chat-widget.js")

        assert response.status_code == 200
        assert "application/javascript" in response.headers.get("content-type", "")
        assert response.headers.get("cache-control") == "public, max-age=300, must-revalidate"
        assert response.headers.get("x-content-type-options") == "nosniff"
        assert response.headers.get("etag")
        assert response.content == WIDGET_FILE.read_bytes()

    def test_etag_conditional_get_returns_304(self) -> None:
        client = TestClient(main_module.app)
        first = client.get("/widget/chat-widget.js")
        etag = first.headers["etag"]

        second = client.get("/widget/chat-widget.js", headers={"If-None-Match": etag})
        assert second.status_code == 304
        assert second.content == b""

    def test_missing_widget_bundle_returns_404(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        missing_path: Any = tmp_path / "does-not-exist.js"
        monkeypatch.setattr(main_module, "WIDGET_BUNDLE_PATH", missing_path)

        client = TestClient(main_module.app)
        response = client.get("/widget/chat-widget.js")

        assert response.status_code == 404
        assert response.json() == {"detail": "Widget bundle not found."}
