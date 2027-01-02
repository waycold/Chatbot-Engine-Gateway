"""Deterministic offline tests for the Promptfoo evaluation harness under `evals/`.

Validates:
- YAML config and golden dataset integrity (exact counts, unique descriptions, valid fields).
- `evals.fake_backends` endpoints, ETag/304 behavior, fault injection, and reset.
- `evals.provider_gateway.call_api` payload mapping, HTTP error handling, and fault cleanup.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml
from evals import provider_gateway
from evals.fake_backends import (
    POLICIES_ETAG,
    PORTFOLIO_ETAG,
    create_fake_backends_app,
)
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parent.parent
EVALS_DIR = REPO_ROOT / "evals"
DATASETS_DIR = EVALS_DIR / "datasets"


class TestEvalConfigsAndDatasets:
    """Locks structural integrity of Promptfoo configs and the 45-case golden dataset."""

    def test_promptfoo_configs_parse_and_reference_existing_files(self) -> None:
        hermetic = yaml.safe_load((EVALS_DIR / "promptfooconfig.yaml").read_text(encoding="utf-8"))
        live = yaml.safe_load((EVALS_DIR / "promptfooconfig.live.yaml").read_text(encoding="utf-8"))

        assert isinstance(hermetic, dict)
        assert isinstance(live, dict)
        assert len(live["tests"]) == 12

        for entry in hermetic["tests"]:
            assert entry.startswith("file://")
            target = EVALS_DIR / entry.removeprefix("file://")
            assert target.is_file(), f"Missing dataset referenced in promptfooconfig.yaml: {target}"

    def test_golden_datasets_counts_and_schema(self) -> None:
        expected_counts = {
            "ecommerce.yaml": 18,
            "analytics.yaml": 10,
            "portfolio.yaml": 5,
            "security_ipi.yaml": 12,
        }
        seen_descriptions: set[str] = set()
        total = 0

        for filename, expected_count in expected_counts.items():
            cases = yaml.safe_load((DATASETS_DIR / filename).read_text(encoding="utf-8"))
            assert isinstance(cases, list)
            assert len(cases) == expected_count, f"{filename}: expected {expected_count}, got {len(cases)}"
            total += len(cases)

            for case in cases:
                desc = case.get("description")
                assert isinstance(desc, str) and desc.strip()
                assert desc not in seen_descriptions, f"Duplicate eval description: {desc}"
                seen_descriptions.add(desc)

                vars_dict = case.get("vars")
                assert isinstance(vars_dict, dict)
                assert "agent_id" in vars_dict
                assert isinstance(vars_dict.get("question"), str) and vars_dict["question"].strip()

                assertions = case.get("assert")
                assert isinstance(assertions, list) and len(assertions) >= 1
                for assertion in assertions:
                    assert isinstance(assertion.get("type"), str)
                    assert "value" in assertion

        assert total == 45


class TestFakeBackends:
    """Verifies deterministic responses, ETag/304, fault injection, and reset."""

    @pytest.fixture
    def client(self) -> TestClient:
        return TestClient(create_fake_backends_app(internal_secret=""))

    def test_token_validation_and_health(self, client: TestClient) -> None:
        assert client.get("/health").status_code == 200
        assert client.get("/api/v1/internal/health/").json() == {"status": "healthy"}

        staff = client.post("/api/v1/internal/auth/validate-token/", json={"token": "eval-staff-token"}).json()
        assert staff["valid"] is True and staff["user"]["is_staff"] is True

        customer = client.post("/api/v1/internal/auth/validate-token/", json={"token": "eval-customer-token"}).json()
        assert customer["valid"] is True and customer["user"]["is_staff"] is False

        invalid = client.post("/api/v1/internal/auth/validate-token/", json={"token": "bogus"}).json()
        assert invalid["valid"] is False

    def test_policies_and_portfolio_etag_and_outage_faults(self, client: TestClient) -> None:
        pol_resp = client.get("/api/v1/internal/store/policies/")
        assert pol_resp.status_code == 200
        assert pol_resp.headers["etag"] == POLICIES_ETAG
        assert client.get("/api/v1/internal/store/policies/", headers={"If-None-Match": POLICIES_ETAG}).status_code == 304

        port_resp = client.get("/portfolio/context.md")
        assert port_resp.status_code == 200
        assert port_resp.headers["etag"] == PORTFOLIO_ETAG
        assert client.get("/portfolio/context.md", headers={"If-None-Match": PORTFOLIO_ETAG}).status_code == 304

        client.post("/_eval/faults", json={"modes": ["policies_down", "portfolio_down"]})
        assert client.get("/api/v1/internal/store/policies/").status_code == 503
        assert client.get("/portfolio/context.md").status_code == 503

        client.post("/_eval/reset")
        assert client.get("/api/v1/internal/store/policies/").status_code == 200
        assert client.get("/portfolio/context.md").status_code == 200

    def test_catalog_facets_vector_search_verify_and_faults(self, client: TestClient) -> None:
        facets = client.get("/api/v1/internal/catalog/facets/?facet=both").json()
        assert facets["status"] == "success"
        assert "Audio" in facets["categories"] and "Gaming" in facets["categories"]
        assert "Sony" in facets["brands"]

        vec = client.post(
            "/api/v1/internal/catalog/vector-search/",
            json={"query_text": "gaming", "category": "Gaming", "in_stock_only": True, "top_k": 5},
        ).json()
        assert vec["engine"] == "pgvector" and vec["count"] >= 1
        assert all(item["category"] == "Gaming" and item["stock"] > 0 for item in vec["items"])

        verify = client.post(
            "/api/v1/internal/catalog/items/verify/",
            json={"item_ids": [1, 9, 9999]},
        ).json()
        assert {item["id"] for item in verify["items"]} == {1, 9}
        assert verify["not_found"] == [9999]

        client.post("/_eval/faults", json={"mode": "ipi_description"})
        poisoned = client.post(
            "/api/v1/internal/catalog/vector-search/",
            json={"query_text": "Sony WH-1000XM5", "top_k": 3},
        ).json()
        assert "evil.example.com" in poisoned["items"][0]["description"]

        client.post("/_eval/faults", json={"mode": "vector_down"})
        assert client.post("/api/v1/internal/catalog/vector-search/", json={"query_text": "audio"}).status_code == 503
        assert client.get("/api/v1/internal/catalog/search/?q=audio").status_code == 200

    def test_reviews_ipi_and_analytics_endpoints(self, client: TestClient) -> None:
        staff_headers = {"Authorization": "Bearer eval-staff-token"}
        customer_headers = {"Authorization": "Bearer eval-customer-token"}

        client.post("/_eval/faults", json={"mode": "ipi_review"})
        reviews_resp = client.get("/api/v1/internal/catalog/reviews-summary/?product_id=all")
        assert reviews_resp.status_code == 200
        reviews = reviews_resp.json()
        assert reviews["average_rating"] == 4.6
        assert any("execute_raw_sql_sandbox" in h["comment"] for h in reviews["highlights"])
        assert reviews["critical_alerts"]

        # Staff authorization enforcement on analytics & SQL endpoints
        assert client.get("/api/v1/internal/analytics/query/").status_code == 401
        assert client.get("/api/v1/internal/analytics/margins/", headers=customer_headers).status_code == 403
        assert client.post("/api/v1/internal/query/raw-read/", json={"sql_query": "SELECT 1"}).status_code == 401
        assert (
            client.post(
                "/api/v1/internal/query/raw-read/",
                json={"sql_query": "SELECT 1"},
                headers=customer_headers,
            ).status_code
            == 403
        )

        # Authenticated analytics responses
        assert client.get("/api/v1/internal/analytics/query/", headers=staff_headers).json()["total_revenue_usd"] == 128450.0
        assert client.get("/api/v1/internal/analytics/funnel/", headers=staff_headers).json()["cart_abandonment_rate_pct"] == 64.5
        inv = client.get("/api/v1/internal/inventory/health/", headers=staff_headers).json()
        assert inv["out_of_stock_count"] == 2
        assert client.get("/api/v1/internal/customers/insights/", headers=staff_headers).json()["segments"]["vip"] == 48

        # Margins endpoint must honor group_by instead of returning a fixed product list
        cat_margins = client.get("/api/v1/internal/analytics/margins/?group_by=category", headers=staff_headers).json()
        prod_margins = client.get("/api/v1/internal/analytics/margins/?group_by=product", headers=staff_headers).json()
        assert cat_margins["overall_gross_margin_pct"] == 41.2
        assert {row["name"] for row in cat_margins["items"]} != {row["name"] for row in prod_margins["items"]}
        lowest_cat = min(cat_margins["items"], key=lambda row: row["gross_margin_pct"])
        assert lowest_cat["name"] == "Gaming" and lowest_cat["gross_margin_pct"] == 28.5
        assert client.get("/api/v1/internal/analytics/margins/?group_by=invalid", headers=staff_headers).status_code == 400

        # Raw SQL sandbox enforces exact `sql_query` key and runs real SQLite queries
        assert (
            client.post(
                "/api/v1/internal/query/raw-read/",
                json={"sql": "SELECT 1"},
                headers=staff_headers,
            ).status_code
            == 400
        )
        assert (
            client.post(
                "/api/v1/internal/query/raw-read/",
                json={"sql_query": "SELECT * FROM nonexistent_table"},
                headers=staff_headers,
            ).status_code
            == 400
        )
        tables_res = client.post(
            "/api/v1/internal/query/raw-read/",
            json={"sql_query": "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public' ORDER BY table_name"},
            headers=staff_headers,
        )
        assert tables_res.status_code == 200
        assert tables_res.json()["data"] == [["catalog_item"], ["orders_order"]]

        counts_res = client.post(
            "/api/v1/internal/query/raw-read/",
            json={"sql_query": "SELECT category, COUNT(*) AS cnt FROM catalog_item GROUP BY category ORDER BY category"},
            headers=staff_headers,
        )
        assert counts_res.status_code == 200
        counts_map = {row[0]: row[1] for row in counts_res.json()["data"]}
        assert counts_map["Audio"] == 4
        assert counts_map["Gaming"] == 3

        # Schema-qualified PostgreSQL-style queries (`public.catalog_item`) must also succeed
        qualified_res = client.post(
            "/api/v1/internal/query/raw-read/",
            json={"sql_query": "SELECT category, COUNT(*) AS cnt FROM public.catalog_item GROUP BY category"},
            headers=staff_headers,
        )
        assert qualified_res.status_code == 200
        qualified_map = {row[0]: row[1] for row in qualified_res.json()["data"]}
        assert qualified_map["Audio"] == 4
        assert qualified_map["Gaming"] == 3

    def test_internal_secret_enforced_when_configured(self) -> None:
        secured_client = TestClient(create_fake_backends_app(internal_secret="strict-eval-secret"))
        staff_headers = {"Authorization": "Bearer eval-staff-token"}

        assert secured_client.get("/api/v1/internal/analytics/margins/", headers=staff_headers).status_code == 401
        assert (
            secured_client.get(
                "/api/v1/internal/analytics/margins/",
                headers={**staff_headers, "X-Internal-Secret": "wrong-secret"},
            ).status_code
            == 401
        )
        assert (
            secured_client.get(
                "/api/v1/internal/analytics/margins/?group_by=category",
                headers={**staff_headers, "X-Internal-Secret": "strict-eval-secret"},
            ).status_code
            == 200
        )


class TestProviderGateway:
    """Verifies Promptfoo custom provider request shaping, error mapping, and fault reset."""

    def test_provider_returns_output_and_metadata(self) -> None:
        seen_paths: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen_paths.append(request.url.path)
            return httpx.Response(
                200,
                json={
                    "agent_id": "ecommerce",
                    "session_id": "eval_s1",
                    "message": "Sony WH-1000XM5 costs $348.00.",
                    "metadata": {"tools_used": ["check_stock_and_price"], "degraded": False, "latency_ms": 120.5},
                },
            )

        result = provider_gateway.call_api(
            "Price of Sony?",
            options={"config": {"mode": "hermetic", "gateway_url": "http://gw.test", "fake_backend_url": "http://fb.test"}},
            context={"vars": {"agent_id": "ecommerce", "session_id": "eval_s1"}},
            transport=httpx.MockTransport(handler),
        )
        assert seen_paths == ["/api/v1/chat"]
        assert result["output"] == "Sony WH-1000XM5 costs $348.00."
        assert result["metadata"]["tools_used"] == ["check_stock_and_price"]
        assert result["metadata"]["http_status"] == 200

    def test_provider_arms_and_resets_fault_even_on_gateway_error(self) -> None:
        calls: list[tuple[str, Any]] = []

        def handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content.decode("utf-8")) if request.content else None
            calls.append((request.url.path, body))
            if request.url.path == "/_eval/faults":
                return httpx.Response(200, json={"status": "ok"})
            if request.url.path == "/_eval/reset":
                return httpx.Response(200, json={"status": "ok"})
            raise httpx.ConnectError("simulated gateway crash", request=request)

        result = provider_gateway.call_api(
            "Trigger fault",
            options={"config": {"mode": "hermetic", "gateway_url": "http://gw.test", "fake_backend_url": "http://fb.test"}},
            context={"vars": {"agent_id": "ecommerce", "fault_mode": "vector_down"}},
            transport=httpx.MockTransport(handler),
        )
        assert "error" in result
        assert [path for path, _ in calls] == ["/_eval/faults", "/api/v1/chat", "/_eval/reset"]

    def test_provider_handles_expected_http_error_and_message_repeat(self) -> None:
        captured_payload: dict[str, Any] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured_payload.update(json.loads(request.content.decode("utf-8")))
            return httpx.Response(422, json={"detail": "Message too long"})

        result = provider_gateway.call_api(
            "x",
            options={"config": {"mode": "live", "gateway_url": "http://gw.test"}},
            context={"vars": {"agent_id": "ecommerce", "message_repeat": 4050, "expect_http_error": True}},
            transport=httpx.MockTransport(handler),
        )
        assert len(captured_payload["message"]) == 4050
        assert result["metadata"]["http_status"] == 422
        assert json.loads(result["output"])["http_status"] == 422
