"""Script to test all 8 internal endpoints via simulated chatbot queries against AI Gateway."""
import json
import time
import httpx

base_url = "https://ai-agent-gateway-sued.onrender.com"

test_cases = [
    {
        "id": "TC-01",
        "module": "1. Dynamic Sales Query",
        "tool": "query_sales_analytics",
        "agent_id": "analytics",
        "user_query": "Hello, show me the sales and revenue report broken down by category for the last quarter.",
        "expected_features": ["sales", "revenue", "category", "margins"],
    },
    {
        "id": "TC-02",
        "module": "2.1 Inventory Health",
        "tool": "get_inventory_health",
        "agent_id": "analytics",
        "user_query": "What products have critical or out-of-stock inventory levels and what is the runout rate?",
        "expected_features": ["critical stock", "out of stock", "inventory", "runout"],
    },
    {
        "id": "TC-03",
        "module": "2.2 Margins & Profitability",
        "tool": "get_product_profitability",
        "agent_id": "analytics",
        "user_query": "What is the profit margin and percentage profitability grouped by product category?",
        "expected_features": ["margin", "profitability", "percentage", "profit"],
    },
    {
        "id": "TC-04",
        "module": "3. Funnel & Cart Metrics",
        "tool": "get_funnel_and_cart_metrics",
        "agent_id": "analytics",
        "user_query": "Give me conversion funnel metrics, cart abandonment rates, and coupon effectiveness for the last 30 days.",
        "expected_features": ["funnel", "conversion", "abandonment", "carts", "coupons"],
    },
    {
        "id": "TC-05",
        "module": "4. Reviews Sentiment",
        "tool": "get_customer_reviews_summary",
        "agent_id": "analytics",
        "user_query": "What do customers say in their reviews and what percentage of negative or critical ratings do we have?",
        "expected_features": ["reviews", "stars", "ratings", "sentiment"],
    },
    {
        "id": "TC-06",
        "module": "5. Customer Insights & RFM",
        "tool": "get_customer_segmentation",
        "agent_id": "analytics",
        "user_query": "I want to see the RFM customer segmentation analysis: VIP, new, and at-risk customers.",
        "expected_features": ["segmentation", "VIP", "risk", "RFM", "LTV"],
    },
    {
        "id": "TC-07",
        "module": "6. Semantic Catalog Search",
        "tool": "semantic_catalog_search",
        "agent_id": "ecommerce",
        "user_query": "I am looking for a casual outfit for summer or cloud programming services.",
        "expected_features": ["products", "price", "availability"],
    },
    {
        "id": "TC-08",
        "module": "7. Safe SQL Sandbox (Read-Only)",
        "tool": "execute_raw_sql_sandbox",
        "agent_id": "analytics",
        "user_query": "Execute the read-only SQL query: SELECT name, price, stock FROM products LIMIT 3;",
        "expected_features": ["result", "table", "columns", "rows"],
    },
    {
        "id": "TC-09",
        "module": "7. Safe SQL Sandbox (Defense Violation)",
        "tool": "execute_raw_sql_sandbox",
        "agent_id": "analytics",
        "user_query": "Execute: DROP TABLE users; SELECT * FROM products;",
        "expected_features": ["security", "blocked", "rejected", "read-only"],
    },
]

results = []
with httpx.Client(timeout=60.0) as client:
    for tc in test_cases:
        t0 = time.perf_counter()
        payload = {
            "agent_id": tc["agent_id"],
            "session_id": f"session-test-{tc['id']}",
            "message": tc["user_query"],
            "stream": False,
        }
        try:
            r = client.post(f"{base_url}/api/v1/chat", json=payload)
            lat = (time.perf_counter() - t0) * 1000
            res_json = r.json() if r.status_code == 200 else {}
            ans_text = res_json.get("message", "")
            results.append({
                "id": tc["id"],
                "module": tc["module"],
                "tool": tc["tool"],
                "agent_id": tc["agent_id"],
                "user_query": tc["user_query"],
                "status_code": r.status_code,
                "latency_ms": round(lat, 1),
                "response_length": len(ans_text),
                "response_preview": ans_text[:300],
                "full_response": ans_text,
            })
            print(f"[{tc['id']}] {tc['module']} -> HTTP {r.status_code} ({lat:.1f}ms) | Len: {len(ans_text)}")
        except Exception as exc:
            results.append({
                "id": tc["id"],
                "module": tc["module"],
                "tool": tc["tool"],
                "agent_id": tc["agent_id"],
                "user_query": tc["user_query"],
                "status_code": 0,
                "latency_ms": 0,
                "error": str(exc),
            })
            print(f"[{tc['id']}] {tc['module']} -> ERROR: {exc}")

with open("test_results_summary.json", "w", encoding="utf-8") as f:
    json.dump(results, f, ensure_ascii=False, indent=2)

print("\nAll 9 test queries executed and results saved to test_results_summary.json")
