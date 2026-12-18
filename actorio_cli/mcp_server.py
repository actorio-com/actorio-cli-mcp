import base64
import json
from typing import Any

from pydantic import AnyUrl

from anyio import to_thread
from mcp.server import Server
from mcp.server.lowlevel.helper_types import ReadResourceContents
from mcp.types import (
    CallToolResult,
    Icon,
    Resource,
    TextContent,
    Tool,
    ToolAnnotations,
)

from actorio_cli import sheets
from actorio_cli.client import Client, ApiError
from actorio_cli.commands._filters import build_params
from actorio_cli.config import load_config

# Both set by run_http() when serving over Streamable HTTP.
# PUBLIC_BASE_URL: this service's own public URL (an ngrok https URL for
#   local testing), used as the OAuth issuer.
# DJANGO_BASE_URL: where the actual Actorio API lives — HTTP-transport
#   calls use the OAuth-verified caller's own token against this, instead
#   of stdio's single ~/.actorio/config.json.
PUBLIC_BASE_URL: str | None = None
DJANGO_BASE_URL: str | None = None


# ---------------------------------------------------------------------------
# Filter schemas — mirror the webapp filtersets (ecommercer/filters.py), the
# same query params the CLI flags map to. Anything the web UI can filter on,
# an agent can too.
# ---------------------------------------------------------------------------

_PAGINATION_PROPS = {
    "limit": {
        "type": "integer",
        "description": "Results per request (server default: 20; max 100)",
    },
    "offset": {
        "type": "integer",
        "default": 0,
        "description": "Skip this many results",
    },
}

_LOGIC = {
    "type": "string",
    "enum": ["all"],
    "description": "Omit for ANY marketplace; 'all' requires every marketplace to match",
}

_RANGE_FILTER_PROPS = {
    "price_min": {"type": "number", "description": "Min supplier price, VAT incl. (gross)"},
    "price_max": {"type": "number", "description": "Max supplier price, VAT incl. (gross)"},
    "competitive_price_min": {"type": "number"},
    "competitive_price_max": {"type": "number"},
    "competitive_price_logic": _LOGIC,
    "profit_min": {"type": "number", "description": "Min estimated profit per unit"},
    "profit_max": {"type": "number"},
    "profit_logic": _LOGIC,
    "roi_min": {"type": "number", "description": "Min ROI (%)"},
    "roi_max": {"type": "number"},
    "roi_logic": _LOGIC,
    "profit_month_min": {"type": "number", "description": "Min estimated monthly profit"},
    "profit_month_max": {"type": "number"},
    "profit_month_logic": _LOGIC,
    "sales_month_min": {"type": "number", "description": "Min estimated monthly sales"},
    "sales_month_max": {"type": "number"},
    "sales_month_logic": _LOGIC,
}

_COMMON_FILTER_PROPS = {
    "query": {"type": "string", "description": "Keywords (title search)"},
    "upc_list": {"type": "string", "description": "Comma/space separated UPC/EANs"},
    "asin_list": {"type": "string", "description": "Comma/space separated ASINs"},
    "marketplace": {
        "type": "string",
        "enum": ["DE", "ES", "FR", "GB", "IT"],
        "description": "Target Amazon marketplace to compare against (omit = ALL)",
    },
    "price_reference": {
        "type": "string",
        "enum": ["avg30"],
        "description": "Use 30-day average Amazon prices instead of live prices",
    },
    "last_update": {
        "type": "string",
        "enum": ["24", "48"],
        "description": "Only products updated in the last N hours",
    },
    "missing_fba": {"type": "boolean", "description": "Only listings with complete FBA data (excludes incomplete listings)"},
    "exclude_multipack": {"type": "boolean", "description": "Exclude multipacks (pack quantity > 1)"},
    "size": {
        "type": "array",
        "items": {"type": "string"},
        "description": "Size category codes, e.g. LGT_ENV, STD_ENV, SML_PAR",
    },
    "category": {
        "type": "array",
        "items": {"type": "string"},
        "description": "Amazon category codes",
    },
    "sort": {
        "type": "string",
        "description": (
            "Sort key, e.g. profit, -profit (prefix '-' = descending). "
            "Valid keys: identifiers, store_image, store_price, price, "
            "amazon_price, profit, roi, margin, sales_rank, profit_month, "
            "sales_month, last_scan, last_update."
        ),
    },
    **_RANGE_FILTER_PROPS,
}

_PRODUCTS_FILTER_PROPS = {
    **_COMMON_FILTER_PROPS,
    "country": {"type": "string", "description": "Source country code, e.g. DE, ES, GB"},
    "type": {
        "type": "string",
        "enum": ["RTL", "WHL", "UPL", "EXC"],
        "description": "Supplier type: retailer, wholesaler, uploaded, exclusive",
    },
    "store": {
        "type": "array",
        "items": {"type": "string"},
        "description": "Supplier store names",
    },
    "exclude_variations": {"type": "boolean", "description": "Exclude listings with variations"},
    "exclude_hazmat": {"type": "boolean", "description": "Exclude hazmat products"},
    "exclude_suppressed_buybox": {"type": "boolean", "description": "Exclude suppressed-buybox listings"},
    "similarity": {"type": "integer", "description": "Match similarity level (0-3)"},
}

_AMAZON_FILTER_PROPS = {
    **_COMMON_FILTER_PROPS,
    "store": {
        "type": "string",
        "enum": ["amazon.de", "amazon.es", "amazon.fr", "amazon.co.uk", "amazon.it"],
        "description": "Source Amazon marketplace to buy from",
    },
}

# The search flow depends on the transport. Over HTTP a search opens a sheet
# (see sheets.py); over stdio it returns a page of rows. Descriptions must
# match, or agents mis-plan credit spend.

_SEARCH_NOTE_STDIO = (
    "This search costs 1 credit and returns full product rows (up to "
    "`limit`, default 20; large pages may be truncated by the host). The "
    "response includes _meta.credits (cost of this call, remaining balance, "
    "reset date) — report the user's remaining balance along with the "
    "results. For the next page, call again with the same filters and a "
    "higher offset (each call costs 1 credit)."
)


def _build_tools(http: bool) -> list[Tool]:
    """Tools for the transport in use. Over HTTP, searches open a sheet and
    query_sheet reads it."""
    if http:
        search_note = sheets.SEARCH_NOTE
        extra_props = sheets.REFRESH_PROP
        meta = {"_meta": sheets.view_meta()}
    else:
        search_note = _SEARCH_NOTE_STDIO
        extra_props = _PAGINATION_PROPS
        meta = {}

    tools = [
        Tool(
            name="search_products",
            title="Search products",
            description=(
                "Search Actorio's product catalog (EU retailers/wholesalers matched "
                "to Amazon listings with profit/ROI estimates). Supports every filter "
                "the web UI has. " + search_note
            ),
            inputSchema={
                "type": "object",
                "properties": {**_PRODUCTS_FILTER_PROPS, **extra_props},
            },
            annotations=ToolAnnotations(readOnlyHint=True),
            **meta,
        ),
        Tool(
            name="search_favorites",
            title="Search favorites",
            description=(
                "Search the current user's favorited products (same filters as "
                "search_products). " + search_note
            ),
            inputSchema={
                "type": "object",
                "properties": {**_PRODUCTS_FILTER_PROPS, **extra_props},
            },
            annotations=ToolAnnotations(readOnlyHint=True),
            **meta,
        ),
        Tool(
            name="search_amazon",
            title="Search Amazon Flip",
            description=(
                "Amazon Flip search: Amazon-to-Amazon EU arbitrage (buy on one "
                "marketplace, sell on another) with fees, buybox and profit data. "
                + search_note
            ),
            inputSchema={
                "type": "object",
                "properties": {**_AMAZON_FILTER_PROPS, **extra_props},
            },
            annotations=ToolAnnotations(readOnlyHint=True),
            **meta,
        ),
        Tool(
            name="get_usage",
            title="Check credit balance",
            description="Get the user's CLI credit balance, monthly allowance and period reset date.",
            inputSchema={"type": "object", "properties": {}},
            annotations=ToolAnnotations(readOnlyHint=True),
        ),
    ]
    if http:
        tools += sheets.build_tools()
    return tools


# Module-level stdio variant, kept for imports/tests; `list_tools` builds
# the transport-correct list at request time.
TOOLS: list[Tool] = _build_tools(http=False)

_SHEET_TOOLS = {"query_sheet", "sheet_page"}

_KIND_BY_TOOL = {
    "search_products": "products",
    "search_favorites": "favorites",
    "search_amazon": "amazon",
}


# MCP schema param name → API query param name. The tool schema exposes the
# filters as what they do ("exclude multipacks"), while the API speaks the
# webapp filterset's names. The old un-prefixed names still work in
# arguments for backward compatibility; the prefixed ones win.
_FLAG_ALIASES = {
    "exclude_multipack": "multipack",
    "exclude_variations": "variations",
    "exclude_hazmat": "hazmat",
    "exclude_suppressed_buybox": "suppressed_buybox",
}


def _to_query_params(args: dict) -> dict:
    """Map tool arguments to webapp query params (same rules as CLI flags)."""
    args = dict(args or {})
    if "query" in args:
        args["keywords"] = args.pop("query")
    for new_key, api_key in _FLAG_ALIASES.items():
        if new_key in args:
            args[api_key] = args.pop(new_key)
    return build_params(**args)


def _error_text(e: ApiError) -> str:
    if e.code == "out_of_credits":
        return (
            f"Out of credits: {e.message}. The user can run `actorio buy-credits` "
            "or visit their Actorio billing page to top up."
        )
    if e.code == "upgrade_required":
        return f"Upgrade required: {e.message}. This feature needs a higher Actorio plan."
    return f"Error [{e.code}]: {e.message}"


async def _tool_handler(
    name: str, arguments: dict[str, Any]
) -> list[TextContent] | CallToolResult:
    if PUBLIC_BASE_URL:
        # HTTP transport: the caller authenticated via OAuth (see
        # oauth_provider.py); use *their* token, not a shared local one.
        from mcp.server.auth.middleware.auth_context import get_access_token

        access_token = get_access_token()
        if access_token is None:
            return [TextContent(type="text", text="Error: not authenticated.")]
        client = Client(base_url=DJANGO_BASE_URL, token=access_token.token)
    else:
        # stdio transport: unchanged — each user's own `actorio login`.
        cfg = load_config()
        if cfg is None:
            return [TextContent(type="text", text="Error: not logged in. Run `actorio login` in a terminal first.")]
        client = Client(base_url=cfg.base_url, token=cfg.token)

    if PUBLIC_BASE_URL and name in _SHEET_TOOLS:
        return await _sheet_tool(client, name, arguments)

    if name == "get_usage":
        try:
            data = client.usage()
        except ApiError as e:
            return [TextContent(type="text", text=_error_text(e))]
        return [TextContent(type="text", text=json.dumps(data, default=str))]

    # Search tools
    kind = _KIND_BY_TOOL.get(name)
    if kind is None:
        return [TextContent(type="text", text=f"Unknown tool: {name}")]

    args = dict(arguments or {})

    # There are no exports (#10). Hosts holding an older tool list may still
    # send buy_quote_id or export_format: refuse the first without charging,
    # and ignore the second.
    if args.pop("buy_quote_id", None):
        return _error_result(
            "Error: exports are not available. Results can only be read in "
            "the chat; run the search again without buy_quote_id."
        )
    args.pop("export_format", None)

    if PUBLIC_BASE_URL:
        # Older tool lists still send paging; a sheet has every row, so it
        # means nothing here.
        for key in ("limit", "offset"):
            args.pop(key, None)
        refresh = args.pop("refresh", None) is True
        params = _to_query_params(args)
        try:
            data = await to_thread.run_sync(
                lambda: client.open_sheet(kind, params, refresh=refresh)
            )
        except ApiError as e:
            return _error_result(_error_text(e))
        return sheets.open_result(kind, data, client.last_credits)

    # Pull out pagination before query-param conversion
    raw_limit = args.pop("limit", None)
    limit = int(raw_limit) if raw_limit is not None else None
    offset = int(args.pop("offset", 0))
    params = _to_query_params(args)

    # Search — 1 credit
    try:
        data = client.search(kind, params, limit=limit, offset=offset)
    except ApiError as e:
        return [TextContent(type="text", text=_error_text(e))]

    data = dict(data)
    pagination = data.get("pagination") or {}
    total = pagination.get("total") or 0
    shown = len(data.get("results") or [])

    # Order matters here. A full-fidelity product row is ~5KB (186 fields),
    # so a 10-result page is ~50KB / ~12k tokens, and MCP hosts truncate
    # large tool results — ChatGPT demonstrably does. json.dumps emits keys
    # in insertion order, so whatever goes last is what the model never
    # sees. Credits and the paging hint are the two things it must not
    # miss, so they lead; the bulky `results` array trails.
    out = {}
    if client.last_credits:
        out["_meta"] = {"credits": client.last_credits}
    if total > offset + shown:
        # Stated in the response body rather than left to the tool schema:
        # a model that just read 12k tokens of product rows reliably acts
        # on an instruction sitting in front of them, and much less
        # reliably on one parameter among 38 in the input schema.
        out["_hint"] = (
            f"Showing {shown} of {total} matches. For the next page, call "
            f"{name} again with the same filters and offset={offset + shown} "
            f"(costs 1 more credit)."
        )
    out.update(data)
    return [TextContent(type="text", text=json.dumps(out, default=str))]


def _register_sheet_view(server: Server) -> None:
    @server.list_resources()
    async def _resources() -> list[Resource]:
        return [
            Resource(
                uri=AnyUrl(sheets.VIEW_URI),
                name="Actorio sheet",
                description="Interactive table for search results",
                mimeType=sheets.VIEW_MIME,
                _meta=sheets.resource_meta(),
            )
        ]

    @server.read_resource()
    async def _read(uri: AnyUrl) -> list[ReadResourceContents]:
        if not str(uri).startswith(sheets.VIEW_URI_PREFIX):
            raise ValueError(f"Unknown resource: {uri}")
        return [
            ReadResourceContents(
                content=sheets.VIEW_HTML,
                mime_type=sheets.VIEW_MIME,
                meta=sheets.resource_meta(),
            )
        ]


async def _sheet_tool(client, name: str, arguments: dict) -> CallToolResult:
    args = dict(arguments or {})
    sheet_id = str(args.pop("sheet_id", "") or "")
    if not sheet_id:
        return _error_result("Error: sheet_id is required. Run a search first to get one.")
    try:
        data = await to_thread.run_sync(lambda: client.query_sheet(sheet_id, args))
        return sheets.page_result(data)
    except ApiError as e:
        return _error_result(_error_text(e))


def _error_result(text: str) -> CallToolResult:
    return CallToolResult(content=[TextContent(type="text", text=text)], isError=True)


def make_server() -> Server:
    server = Server(
        "actorio",
        version="0.1.0",
        website_url="https://actorio.com",
        icons=[
            Icon(
                src="https://static.actorio.com/favicon.ico",
                mimeType="image/vnd.microsoft.icon",
                sizes=["16x16", "32x32"],
            )
        ],
    )

    @server.list_tools()
    async def _list() -> list[Tool]:
        return _build_tools(http=PUBLIC_BASE_URL is not None)

    @server.call_tool()
    async def _call(name: str, arguments: dict[str, Any]) -> list[TextContent] | CallToolResult:
        return await _tool_handler(name, arguments)

    if PUBLIC_BASE_URL is not None:
        _register_sheet_view(server)

    return server


def run() -> None:
    import asyncio
    from mcp.server.stdio import stdio_server

    async def _main():
        async with stdio_server() as (read, write):
            server = make_server()
            await server.run(read, write, server.create_initialization_options())

    asyncio.run(_main())


def _detect_ngrok_public_url() -> str | None:
    """Best-effort: if ngrok's local API is up (its default web console),
    grab the https tunnel URL so callers don't have to pass --public-url
    by hand every time the tunnel restarts with a new address."""
    import httpx

    try:
        resp = httpx.get("http://127.0.0.1:4040/api/tunnels", timeout=1.0)
        for tunnel in resp.json().get("tunnels", []):
            if tunnel.get("proto") == "https":
                return tunnel["public_url"]
    except Exception:
        return None
    return None


def build_http_app(
    host: str = "127.0.0.1",
    port: int = 8765,
    public_url: str | None = None,
    api_base_url: str | None = None,
):
    """Builds the Streamable HTTP ASGI app (OAuth + /mcp routes) without
    starting a server — split out from run_http() so tests can exercise
    routing/auth wiring directly (e.g. with Starlette's TestClient) instead
    of needing a real running process."""
    import os

    from starlette.applications import Starlette
    from starlette.middleware import Middleware
    from starlette.middleware.authentication import AuthenticationMiddleware
    from starlette.routing import Route
    from pydantic import AnyHttpUrl

    from mcp.server.auth.middleware.auth_context import AuthContextMiddleware
    from mcp.server.auth.middleware.bearer_auth import BearerAuthBackend, RequireAuthMiddleware
    from mcp.server.auth.routes import (
        build_resource_metadata_url,
        create_auth_routes,
        create_protected_resource_routes,
    )
    from mcp.server.auth.settings import ClientRegistrationOptions, RevocationOptions
    from mcp.server.streamable_http_manager import StreamableHTTPSessionManager

    from actorio_cli.oauth_provider import ActorioOAuthProvider, ActorioTokenVerifier

    global PUBLIC_BASE_URL, DJANGO_BASE_URL
    PUBLIC_BASE_URL = (public_url or _detect_ngrok_public_url() or f"http://{host}:{port}").rstrip("/")
    DJANGO_BASE_URL = (api_base_url or "http://127.0.0.1:9000").rstrip("/")

    internal_secret = os.environ.get("MCP_OAUTH_INTERNAL_SECRET", "")
    if not internal_secret:
        raise RuntimeError(
            "MCP_OAUTH_INTERNAL_SECRET must be set in the environment — it's the shared "
            "secret this service uses to call Django's internal OAuth endpoints."
        )

    oauth_provider = ActorioOAuthProvider(django_base_url=DJANGO_BASE_URL, internal_secret=internal_secret)
    token_verifier = ActorioTokenVerifier(django_base_url=DJANGO_BASE_URL)

    server = make_server()
    session_manager = StreamableHTTPSessionManager(app=server, stateless=True)

    async def handle_mcp(scope, receive, send):
        await session_manager.handle_request(scope, receive, send)

    resource_metadata_url = build_resource_metadata_url(AnyHttpUrl(f"{PUBLIC_BASE_URL}/mcp"))

    routes = [
        *create_auth_routes(
            oauth_provider,
            issuer_url=AnyHttpUrl(PUBLIC_BASE_URL),
            client_registration_options=ClientRegistrationOptions(enabled=True),
            revocation_options=RevocationOptions(enabled=True),
        ),
        *create_protected_resource_routes(
            resource_url=AnyHttpUrl(f"{PUBLIC_BASE_URL}/mcp"),
            authorization_servers=[AnyHttpUrl(PUBLIC_BASE_URL)],
        ),
        # Route (exact path), not Mount — avoids Mount's bare-path 307
        # redirect and matches the SDK's own reference wiring in
        # mcp/server/fastmcp/server.py's streamable_http_app().
        Route("/mcp", endpoint=RequireAuthMiddleware(handle_mcp, required_scopes=[],
                                                      resource_metadata_url=resource_metadata_url)),
    ]

    return Starlette(
        routes=routes,
        middleware=[
            Middleware(AuthenticationMiddleware, backend=BearerAuthBackend(token_verifier)),
            Middleware(AuthContextMiddleware),
        ],
        lifespan=lambda app: session_manager.run(),
    )


def run_http(
    host: str = "127.0.0.1",
    port: int = 8765,
    public_url: str | None = None,
    api_base_url: str | None = None,
) -> None:
    """Serve over Streamable HTTP, for remote clients (e.g. ChatGPT/Claude.ai
    custom connectors) that can't launch a local stdio subprocess like
    Claude Code or Codex do. Each caller authenticates via OAuth (see
    oauth_provider.py) and gets their own Actorio account/quota — this
    process holds no per-user config file and no database of its own;
    everything about identity and billing lives in the Django API at
    api_base_url, reached only over HTTP."""
    import uvicorn

    app = build_http_app(host=host, port=port, public_url=public_url, api_base_url=api_base_url)
    print(f"MCP public base URL (OAuth issuer): {PUBLIC_BASE_URL}")
    print(f"Actorio API base URL: {DJANGO_BASE_URL}")
    uvicorn.run(app, host=host, port=port)
