"""Tool Calling and Function Calling declarations for Google GenAI agents."""
import logging
from typing import Any, Callable, Coroutine, Iterable, Optional
from app.services.catalog_search import (
    find_similar_products_with_fallback,
    semantic_catalog_search_with_fallback,
)
from app.services.django_api import DjangoCatalogError, get_django_api_service

logger = logging.getLogger("ai_gateway.agents.tools")

# Name of the privileged read-only SQL console. Declared as a constant (instead of an
# inline literal at every call site) because two independent authorization layers must
# agree on exactly which tool is the privileged one.
SQL_SANDBOX_TOOL_NAME = "execute_raw_sql_sandbox"

# Strict allowlist of safe, non-user-authored fields preserved when
# `get_customer_reviews_summary` runs with `include_raw_text=False`. Using an allowlist
# (never a denylist) ensures any new free-text field added by Django cannot slip past
# the SQL taint-guard.
_SAFE_REVIEW_SCALAR_KEYS: frozenset[str] = frozenset({
    "status",
    "product_id",
    "sentiment",
    "total_reviews",
    "average_rating",
    "source",
    "error",
})
_SAFE_REVIEW_NUMERIC_MAP_KEYS: frozenset[str] = frozenset({
    "rating_distribution",
    "sentiment_summary",
})

# Lookup-only catalog fields projected by `lookup_catalog_product` for AnalyticsAgent.
# Deliberately omits free-text `description` to prevent catalog IPI payloads from
# entering a SQL-capable analytics turn.
_SAFE_ANALYTICS_CATALOG_FIELDS: tuple[str, ...] = (
    "id",
    "title",
    "slug",
    "price",
    "stock",
    "brand",
    "category",
    "in_stock",
    "currency",
)


def _coerce_bool(value: Any, default: bool = False) -> bool:
    """Safely parses model-supplied booleans (treating string 'false'/'0' as False)."""
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"true", "1", "yes"}:
            return True
        if lowered in {"false", "0", "no", ""}:
            return False
    return bool(value)


def _coerce_optional_limit(raw: Any, *, default: Optional[int] = None, max_value: int = 50) -> Optional[int]:
    """Safely coerces an optional tool `limit` arg without crashing on None or empty string."""
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return default
    return max(1, min(int(raw), max_value))


def _sanitize_numeric_review_summary(raw: dict[str, Any]) -> dict[str, Any]:
    """Projects a reviews summary payload onto strictly allowlisted numeric/metadata fields."""
    sanitized: dict[str, Any] = {}
    for key in _SAFE_REVIEW_SCALAR_KEYS:
        if key in raw:
            val = raw[key]
            if val is None or isinstance(val, (str, int, float, bool)):
                sanitized[key] = val
    for key in _SAFE_REVIEW_NUMERIC_MAP_KEYS:
        val = raw.get(key)
        if isinstance(val, dict):
            sanitized[key] = {
                k: v
                for k, v in val.items()
                if isinstance(k, str) and (v is None or isinstance(v, (int, float, bool)))
            }
    sanitized["raw_text_included"] = False
    return sanitized

# Schema definitions for Google GenAI function declarations
ANALYTICS_TOOL_DECLARATIONS = [
    {
        "name": "query_sales_analytics",
        "description": (
            "Queries aggregated sales metrics, total revenue, units sold, costs, gross profit, "
            "and margin % grouped by dimension (including per-product best-seller rankings via "
            "dimension='product' and optional sort_by/limit)."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "date_from": {
                    "type": "STRING",
                    "description": "Start date in YYYY-MM-DD format (optional)",
                },
                "date_to": {
                    "type": "STRING",
                    "description": "End date in YYYY-MM-DD format (optional)",
                },
                "dimension": {
                    "type": "STRING",
                    "description": (
                        "Grouping dimension: 'product', 'category', 'brand', 'supplier', "
                        "'payment_method', 'country', 'day', 'week', 'month', 'quarter'"
                    ),
                    "enum": [
                        "product",
                        "category",
                        "brand",
                        "supplier",
                        "payment_method",
                        "country",
                        "day",
                        "week",
                        "month",
                        "quarter",
                    ],
                },
                "sort_by": {
                    "type": "STRING",
                    "description": "Optional ranking metric (especially for dimension='product'): 'revenue', 'units', 'orders', 'profit'",
                    "enum": ["revenue", "units", "orders", "profit"],
                },
                "limit": {
                    "type": "INTEGER",
                    "description": "Optional maximum rows to return (max 50)",
                },
            },
        },
    },
    {
        "name": "get_inventory_health",
        "description": "Queries inventory health status, critical stock, out of stock items, valuation, and 30-day runout velocity.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "status_filter": {
                    "type": "STRING",
                    "description": "Status filter: 'all', 'critical', 'out_of_stock', 'healthy'",
                    "enum": ["all", "critical", "out_of_stock", "healthy"],
                },
                "limit": {
                    "type": "INTEGER",
                    "description": "Maximum number of products to list (max 50)",
                },
            },
        },
    },
    {
        "name": "get_product_profitability",
        "description": (
            "Calculates and queries profitability ranking and gross margin % (((Sales - Costs)/Sales)*100) "
            "by product, category, brand, or supplier. Supports date filters, sort_by ('margin', 'revenue', "
            "'profit', 'units'), and order_by (e.g. 'margin_asc' for lowest margin or 'units_desc' for top sellers)."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "group_by": {
                    "type": "STRING",
                    "description": "Grouping: 'product', 'category', 'brand', 'supplier'",
                    "enum": ["product", "category", "brand", "supplier"],
                },
                "limit": {
                    "type": "INTEGER",
                    "description": "Maximum items in ranking (use limit=50 when inspecting all categories)",
                },
                "date_from": {
                    "type": "STRING",
                    "description": "Start date in YYYY-MM-DD format (optional). Use when user asks for a specific period.",
                },
                "date_to": {
                    "type": "STRING",
                    "description": "End date in YYYY-MM-DD format (optional). Use when user asks for a specific period.",
                },
                "sort_by": {
                    "type": "STRING",
                    "description": "Optional shorthand metric to rank by: 'margin', 'revenue', 'profit', 'units'",
                    "enum": ["margin", "revenue", "profit", "units"],
                },
                "order_by": {
                    "type": "STRING",
                    "description": (
                        "Optional explicit sort direction: 'margin_desc', 'margin_asc', 'revenue_desc', "
                        "'revenue_asc', 'profit_desc', 'profit_asc', 'units_desc', 'units_asc'"
                    ),
                    "enum": [
                        "margin_desc",
                        "margin_asc",
                        "revenue_desc",
                        "revenue_asc",
                        "profit_desc",
                        "profit_asc",
                        "units_desc",
                        "units_asc",
                    ],
                },
            },
        },
    },
    {
        "name": "get_funnel_and_cart_metrics",
        "description": "Retrieves sales funnel conversion metrics, cart abandonment rates, top abandoned products, and coupon ROI.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "timeframe": {
                    "type": "STRING",
                    "description": "Analysis time window: '7d', '30d', '90d'",
                    "enum": ["7d", "30d", "90d"],
                },
            },
        },
    },
    {
        "name": "get_customer_reviews_summary",
        "description": (
            "Retrieves customer reviews summary, average rating (1-5 stars), and satisfaction distribution. "
            "By default (`include_raw_text=false`) returns only safe numeric aggregations without user-authored "
            "review text so `execute_raw_sql_sandbox` remains available in the same turn. Set `include_raw_text=true` "
            "only when the user explicitly requests review highlights, quotes, or critical alert text."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "product_id": {
                    "type": "STRING",
                    "description": "Product ID to filter reviews (optional, default 'all'). Resolve names via lookup_catalog_product first.",
                },
                "sentiment": {
                    "type": "STRING",
                    "description": "Sentiment filter: 'all', 'positive', 'critical', 'negative'",
                    "enum": ["all", "positive", "critical", "negative"],
                },
                "include_raw_text": {
                    "type": "BOOLEAN",
                    "description": (
                        "Default false (numeric rating & sentiment aggregations only; keeps SQL sandbox enabled). "
                        "Set true only when user asks for verbatim highlights, quotes, or critical alert text."
                    ),
                },
            },
        },
    },
    {
        "name": "get_customer_segmentation",
        "description": "Queries customer segmentation via RFM analysis (VIPs, At-Risk >60d, New <30d), Customer LTV, and geolocation.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "segment": {
                    "type": "STRING",
                    "description": "Target segment: 'all', 'vip', 'at_risk', 'new', 'churned'",
                    "enum": ["all", "vip", "at_risk", "new", "churned"],
                },
            },
        },
    },
    {
        "name": "lookup_catalog_product",
        "description": (
            "Looks up products in the catalog by name/keyword or category to resolve numeric "
            "product IDs (`id`), slugs, current prices, brands, and stock levels before querying "
            "product-specific reviews or analytics."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "query": {
                    "type": "STRING",
                    "description": "Product name, keyword, or partial title to search for (optional).",
                },
                "category": {
                    "type": "STRING",
                    "description": "Optional category name filter.",
                },
                "limit": {
                    "type": "INTEGER",
                    "description": "Maximum number of products to return (default 10, max 25).",
                },
            },
        },
    },
    # NOTE: the old `semantic_catalog_search` declaration used to live here. It moved to
    # CATALOG_RAG_TOOL_DECLARATIONS below, where it gained pgvector semantics and hard
    # metadata filters: catalog retrieval is an e-commerce concern, not an analytics one.
    {
        "name": "execute_raw_sql_sandbox",
        "description": (
            "Safely executes a single read-only PostgreSQL SELECT (or WITH CTE) query in the analytics "
            "database with a 50-row limit. MUST use the real `product_*` tables from the database schema "
            "in system instructions (e.g. product_order, product_orderitem, product_item, product_category, "
            "product_brand, product_supplier, product_comments, product_profile) — never guess generic "
            "names like `sales` or `products`. No SQL comments (`--`, `/*`) and no internal semicolons."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "sql_query": {
                    "type": "STRING",
                    "description": "Read-only PostgreSQL query (single SELECT or WITH CTE, LIMIT <= 50, using real `product_*` tables)",
                },
                "max_rows": {
                    "type": "INTEGER",
                    "description": "Row return limit (max 50)",
                },
            },
            "required": ["sql_query"],
        },
    },
]

# Catalog retrieval tools (Fase 3 RAG). Exposed to the E-Commerce agent only: they are
# the model-driven counterpart of the eager catalog grounding, and none of them can
# reach the analytics SQL console.
CATALOG_RAG_TOOL_DECLARATIONS = [
    {
        "name": "semantic_catalog_search",
        "description": (
            "Searches products in the catalog using semantic similarity (meaning, not just keyword "
            "matching) combined with hard metadata filters (price, category, brand, stock). "
            "Use when the user describes what they want in natural language instead of naming an "
            "exact product. Replaces keyword search: always prefer for fuzzy or conceptual intents."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "query": {
                    "type": "STRING",
                    "description": "Text exactly as expressed by user, without translating or summarizing.",
                },
                "top_k": {
                    "type": "INTEGER",
                    "description": "Maximum results. Default 8, max 20.",
                },
                "min_price": {
                    "type": "NUMBER",
                    "description": "Inclusive minimum price to filter results.",
                },
                "max_price": {
                    "type": "NUMBER",
                    "description": "Inclusive maximum price to filter results.",
                },
                "category": {
                    "type": "STRING",
                    "description": "EXACT category name from list_catalog_facets. Never fabricate one.",
                },
                "brand": {
                    "type": "STRING",
                    "description": "EXACT brand name from list_catalog_facets.",
                },
                "in_stock_only": {
                    "type": "BOOLEAN",
                    "description": "When true, excludes out of stock products. Default true.",
                },
            },
            "required": ["query"],
        },
    },
    {
        "name": "check_stock_and_price",
        "description": (
            "Returns EXACT, real-time stock and price read directly from the database at query "
            "time. ALWAYS use before confirming availability or price, even if those data points "
            "already appeared in semantic_catalog_search, because they may have changed. "
            "Never invent or guess stock or price."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "item_ids": {
                    "type": "ARRAY",
                    "description": "List of numeric product IDs to verify.",
                    "items": {"type": "INTEGER"},
                },
                "slugs": {
                    "type": "ARRAY",
                    "description": "List of product slugs to verify.",
                    "items": {"type": "STRING"},
                },
            },
            "required": [],
        },
    },
    {
        "name": "find_similar_products",
        "description": (
            "Given a product, returns semantically similar items ordered by vector proximity. "
            "Use for queries like 'something like X' or for cross-selling once customer interest "
            "in a product is confirmed."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "item_id": {
                    "type": "INTEGER",
                    "description": "Numeric ID of the reference product.",
                },
                "top_k": {
                    "type": "INTEGER",
                    "description": "Default 5, max 15.",
                },
                "exclude_out_of_stock": {
                    "type": "BOOLEAN",
                    "description": "Default true.",
                },
            },
            "required": ["item_id"],
        },
    },
    {
        "name": "list_catalog_facets",
        "description": (
            "Returns valid category and/or brand values currently in the database. Use "
            "BEFORE filtering semantic_catalog_search by category or brand, to never invent a "
            "name that does not exist in the database."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "facet": {
                    "type": "STRING",
                    "description": "Facet to list: 'category', 'brand' or 'both'.",
                    "enum": ["category", "brand", "both"],
                },
            },
            "required": ["facet"],
        },
    },
    {
        "name": "get_product_reviews",
        "description": (
            "Returns public customer ratings, review count, rating distribution, and review "
            "highlights for a specific product or the store overall (never internal staff alerts)."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "product_id": {
                    "type": "STRING",
                    "description": "Product ID to filter reviews (optional, default 'all')",
                },
                "sentiment": {
                    "type": "STRING",
                    "description": "Sentiment filter: 'all', 'positive', 'critical', 'negative'",
                    "enum": ["all", "positive", "critical", "negative"],
                },
            },
        },
    },
    {
        "name": "browse_catalog",
        "description": (
            "Browses products directly from the catalog without requiring a semantic query. "
            "Use for general requests like 'show me some products', 'what do you sell?', or "
            "'cheapest items in category X'. Supports exact price sorting and optional filters."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "category": {
                    "type": "STRING",
                    "description": "EXACT category name from available catalog facets (optional).",
                },
                "brand": {
                    "type": "STRING",
                    "description": "EXACT brand name from available catalog facets (optional).",
                },
                "in_stock_only": {
                    "type": "BOOLEAN",
                    "description": "When true, excludes out-of-stock products. Default true.",
                },
                "sort_by": {
                    "type": "STRING",
                    "description": "Sort order: 'featured', 'price_asc', or 'price_desc'. Default 'featured'.",
                    "enum": ["featured", "price_asc", "price_desc"],
                },
                "limit": {
                    "type": "INTEGER",
                    "description": "Maximum results to return. Default 8, max 20.",
                },
            },
        },
    },
]

# Full catalogue of dispatchable tools. Note this is the union of what EXISTS, never of
# what a given agent is ALLOWED to call — see `execute_tool(allowed_tools=...)`.
ALL_TOOL_DECLARATIONS = [*ANALYTICS_TOOL_DECLARATIONS, *CATALOG_RAG_TOOL_DECLARATIONS]

# Human-readable labels surfaced to the end user as SSE progress events while a
# chained tool call is running (a warm chain takes 4-7s, a cold one far longer).
TOOL_PROGRESS_LABELS: dict[str, str] = {
    "query_sales_analytics": "Querying sales metrics...",
    "get_inventory_health": "Checking inventory health...",
    "get_product_profitability": "Calculating margins and profitability...",
    "get_funnel_and_cart_metrics": "Analyzing conversion funnel...",
    "get_customer_reviews_summary": "Summarizing customer reviews...",
    "get_customer_segmentation": "Segmenting customers (RFM)...",
    "lookup_catalog_product": "Looking up catalog products...",
    SQL_SANDBOX_TOOL_NAME: "Executing read-only SQL query...",
    "semantic_catalog_search": "Searching catalog...",
    "check_stock_and_price": "Verifying stock and price...",
    "find_similar_products": "Finding similar products...",
    "list_catalog_facets": "Retrieving categories and brands...",
    "get_product_reviews": "Checking product reviews...",
    "browse_catalog": "Browsing catalog...",
}

DEFAULT_TOOL_PROGRESS_LABEL = "Querying data..."


def get_tool_label(tool_name: str) -> str:
    """Returns the progress label displayed while a tool runs.

    Args:
        tool_name: The declared tool name identifier.

    Returns:
        The mapped label, or a generic default for unmapped/unknown tool names.
    """
    return TOOL_PROGRESS_LABELS.get(tool_name, DEFAULT_TOOL_PROGRESS_LABEL)


def _coerce_int_list(raw: Any) -> list[int]:
    """Coerces a model-supplied sequence into a list of ints, dropping bad entries.

    Gemini frequently emits numeric arguments as strings ("12" instead of 12); a single
    non-numeric entry must not abort the whole verification call.

    Args:
        raw: The raw argument value emitted by the model.

    Returns:
        A list of successfully coerced integers (empty when nothing was coercible).
    """
    if raw is None:
        return []
    if not isinstance(raw, (list, tuple, set)):
        raw = [raw]

    coerced: list[int] = []
    for entry in raw:
        try:
            coerced.append(int(entry))
        except (TypeError, ValueError):
            logger.debug("Ignoring non-coercible item id from model: %r", entry)
    return coerced


async def execute_tool(
    tool_name: str,
    tool_args: dict[str, Any],
    user_token: Optional[str] = None,
    allowed_tools: Optional[Iterable[str]] = None,
) -> dict[str, Any]:
    """Dispatches a tool call invocation to the corresponding Django API service method.

    Args:
        tool_name: The declared tool name identifier.
        tool_args: Dictionary of arguments passed by the model.
        user_token: Optional JWT token for authenticated operations.
        allowed_tools: Optional server-side allowlist. When provided, any tool outside
            it is refused WITHOUT dispatching. This is the second authorization layer:
            the first is simply never showing the schema to the model, but a
            hallucinated or prompt-injected tool name would bypass that one alone.

    Returns:
        Dictionary containing the tool execution result.
    """
    if allowed_tools is not None and tool_name not in set(allowed_tools):
        logger.warning(
            "Blocked tool '%s': not in the allowlist for this agent.", tool_name
        )
        return {
            "status": "error",
            "blocked": True,
            "error": f"Tool '{tool_name}' is not enabled for this agent.",
        }

    django_service = get_django_api_service()
    logger.info("Executing tool '%s' with args: %s", tool_name, tool_args)

    try:
        if tool_name == "query_sales_analytics":
            parsed_limit = _coerce_optional_limit(tool_args.get("limit"), default=None, max_value=50)
            return await django_service.query_sales_analytics(
                date_from=tool_args.get("date_from"),
                date_to=tool_args.get("date_to"),
                dimension=tool_args.get("dimension", "category"),
                sort_by=tool_args.get("sort_by"),
                limit=parsed_limit,
                user_token=user_token,
            )

        elif tool_name == "get_inventory_health":
            return await django_service.get_inventory_health(
                status_filter=tool_args.get("status_filter", "all"),
                limit=_coerce_optional_limit(tool_args.get("limit"), default=10, max_value=50) or 10,
                user_token=user_token,
            )

        elif tool_name == "get_product_profitability":
            return await django_service.get_product_profitability(
                group_by=tool_args.get("group_by", "product"),
                limit=_coerce_optional_limit(tool_args.get("limit"), default=10, max_value=50) or 10,
                date_from=tool_args.get("date_from"),
                date_to=tool_args.get("date_to"),
                sort_by=tool_args.get("sort_by"),
                order_by=tool_args.get("order_by"),
                user_token=user_token,
            )

        elif tool_name == "get_funnel_and_cart_metrics":
            return await django_service.get_funnel_and_cart_metrics(
                timeframe=tool_args.get("timeframe", "30d"),
                user_token=user_token,
            )

        elif tool_name == "get_customer_reviews_summary":
            include_raw_text = _coerce_bool(tool_args.get("include_raw_text"), default=False)
            raw = await django_service.get_customer_reviews_summary(
                product_id=tool_args.get("product_id"),
                sentiment=tool_args.get("sentiment", "all"),
                user_token=user_token,
            )
            if isinstance(raw, dict):
                if not include_raw_text:
                    return _sanitize_numeric_review_summary(raw)
                return {**raw, "raw_text_included": True}
            return raw

        elif tool_name == "get_product_reviews":
            raw = await django_service.get_customer_reviews_summary(
                product_id=tool_args.get("product_id"),
                sentiment=tool_args.get("sentiment", "all"),
                user_token=None,
            )
            if isinstance(raw, dict):
                return {k: v for k, v in raw.items() if k != "critical_alerts"}
            return raw

        elif tool_name == "get_customer_segmentation":
            return await django_service.get_customer_segmentation(
                segment=tool_args.get("segment", "all"),
                user_token=user_token,
            )

        elif tool_name == "lookup_catalog_product":
            limit = _coerce_optional_limit(tool_args.get("limit"), default=10, max_value=25) or 10
            raw_query = tool_args.get("query")
            query = str(raw_query).strip() if raw_query is not None and str(raw_query).strip() else None
            raw_category = tool_args.get("category")
            category = str(raw_category).strip() if raw_category is not None and str(raw_category).strip() else None
            try:
                items = await django_service.search_catalog(
                    query=query,
                    category=category,
                    limit=limit,
                )
            except DjangoCatalogError as exc:
                return {"status": "error", "error": str(exc), "items": []}
            projected = [
                {field: item[field] for field in _SAFE_ANALYTICS_CATALOG_FIELDS if field in item}
                for item in items[:limit]
                if isinstance(item, dict)
            ]
            return {
                "status": "success",
                "count": len(projected),
                "items": projected,
            }

        elif tool_name == "semantic_catalog_search":
            # Never raises: degrades to the legacy lexical engine and tags the payload.
            return await semantic_catalog_search_with_fallback(
                query=tool_args.get("query", ""),
                top_k=max(1, min(int(tool_args.get("top_k") or 8), 20)),
                min_price=tool_args.get("min_price"),
                max_price=tool_args.get("max_price"),
                category=tool_args.get("category"),
                brand=tool_args.get("brand"),
                in_stock_only=bool(tool_args.get("in_stock_only", True)),
            )

        elif tool_name == "check_stock_and_price":
            item_ids = _coerce_int_list(tool_args.get("item_ids"))
            raw_slugs = tool_args.get("slugs") or []
            if not isinstance(raw_slugs, (list, tuple, set)):
                raw_slugs = [raw_slugs]
            slugs = [str(slug) for slug in raw_slugs if str(slug).strip()]
            return await django_service.verify_items(
                item_ids=item_ids or None,
                slugs=slugs or None,
            )

        elif tool_name == "find_similar_products":
            return await find_similar_products_with_fallback(
                item_id=int(tool_args.get("item_id", 0)),
                top_k=max(1, min(int(tool_args.get("top_k") or 5), 15)),
                exclude_out_of_stock=bool(tool_args.get("exclude_out_of_stock", True)),
            )

        elif tool_name == "list_catalog_facets":
            return await django_service.get_catalog_facets(facet=tool_args.get("facet", "both"))

        elif tool_name == "browse_catalog":
            limit = max(1, min(int(tool_args.get("limit") or 8), 20))
            in_stock_only = bool(tool_args.get("in_stock_only", True))
            sort_by = str(tool_args.get("sort_by") or "featured").strip().lower()
            brand_filter = str(tool_args.get("brand")).strip().lower() if tool_args.get("brand") else None

            try:
                raw_items = await django_service.search_catalog(
                    query=None,
                    category=tool_args.get("category"),
                    limit=min(max(limit * 3, 20), 50),
                )
            except DjangoCatalogError as exc:
                return {"status": "error", "error": str(exc), "items": []}

            items = list(raw_items) if isinstance(raw_items, list) else []
            if brand_filter:
                items = [
                    item for item in items
                    if isinstance(item, dict) and str(item.get("brand") or "").strip().lower() == brand_filter
                ]
            if in_stock_only:
                items = [
                    item for item in items
                    if isinstance(item, dict) and int(item.get("stock") or 0) > 0
                ]

            if sort_by == "price_asc":
                items.sort(key=lambda item: float(item.get("price") or 0.0))
            elif sort_by == "price_desc":
                items.sort(key=lambda item: float(item.get("price") or 0.0), reverse=True)

            items = items[:limit]
            return {
                "status": "success",
                "count": len(items),
                "items": items,
                "engine": "catalog_browse",
            }

        elif tool_name == SQL_SANDBOX_TOOL_NAME:
            return await django_service.execute_raw_sql_sandbox(
                sql_query=tool_args.get("sql_query", ""),
                max_rows=int(tool_args.get("max_rows", 50)),
                user_token=user_token,
            )

        else:
            logger.warning("Unknown tool '%s' requested.", tool_name)
            return {"status": "error", "error": f"Tool '{tool_name}' is not recognized."}

    except Exception as exc:
        logger.error("Error executing tool '%s': %s", tool_name, exc, exc_info=True)
        return {"status": "error", "error": f"Tool execution failed: {str(exc)}"}
