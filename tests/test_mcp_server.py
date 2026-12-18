import json
import os
import pytest
from unittest.mock import patch, MagicMock
from actorio_cli.config import Config, save_config


@pytest.mark.asyncio
async def test_stdio_transport_never_touches_access_token(isolated_config_path):
    """Locks in the branch split itself: with PUBLIC_BASE_URL unset (the
    stdio default), _tool_handler must use load_config() and must not call
    get_access_token — stdio's per-user ~/.actorio/config.json flow stays
    completely untouched by the new OAuth/HTTP path."""
    import actorio_cli.mcp_server as mcp_server
    assert mcp_server.PUBLIC_BASE_URL is None
    save_config(Config(base_url="https://a", token="t", token_label="l"))
    with patch("actorio_cli.mcp_server.load_config") as mock_load_config, \
         patch("mcp.server.auth.middleware.auth_context.get_access_token") as mock_get_token, \
         patch("actorio_cli.mcp_server.Client") as mock_cls:
        mock_load_config.return_value = Config(base_url="https://a", token="t", token_label="l")
        client = MagicMock()
        client.usage.return_value = {"effective_remaining": 10}
        client.last_credits = None
        mock_cls.return_value = client
        await mcp_server._tool_handler("get_usage", {})
    mock_load_config.assert_called_once()
    mock_get_token.assert_not_called()


@pytest.mark.asyncio
async def test_search_products_tool_returns_json(isolated_config_path):
    save_config(Config(base_url="https://a", token="t", token_label="l"))
    from actorio_cli.mcp_server import _tool_handler
    resp_data = {
        "results": [{"id": 1, "title": "Lego"}],
        "pagination": {"page": 1, "per_page": 20, "total": 1, "has_more": False},
    }
    with patch("actorio_cli.mcp_server.Client") as mock_cls:
        client = MagicMock()
        client.search.return_value = resp_data
        mock_cls.return_value = client
        result = await _tool_handler("search_products", {"query": "lego", "country": "DE"})
    text = result[0].text
    parsed = json.loads(text)
    assert parsed["results"] == resp_data["results"]
    assert client.search.call_args.args[0] == "products"
    assert "keywords" in str(client.search.call_args.args[1])


@pytest.mark.asyncio
async def test_tool_includes_credit_meta_when_present(isolated_config_path):
    save_config(Config(base_url="https://a", token="t", token_label="l"))
    from actorio_cli.mcp_server import _tool_handler
    with patch("actorio_cli.mcp_server.Client") as mock_cls:
        client = MagicMock()
        client.search.return_value = {"results": [], "pagination": {}}
        client.last_credits = {"cost": 1, "remaining": 999, "reset": "x", "warning": None}
        mock_cls.return_value = client
        result = await _tool_handler("search_products", {})
    parsed = json.loads(result[0].text)
    assert parsed["_meta"]["credits"]["cost"] == 1
    assert parsed["_meta"]["credits"]["remaining"] == 999


@pytest.mark.asyncio
async def test_tool_out_of_credits_message(isolated_config_path):
    save_config(Config(base_url="https://a", token="t", token_label="l"))
    from actorio_cli.client import ApiError
    from actorio_cli.mcp_server import _tool_handler
    with patch("actorio_cli.mcp_server.Client") as mock_cls:
        client = MagicMock()
        client.search.side_effect = ApiError(code="out_of_credits", message="0 left", status=402)
        mock_cls.return_value = client
        result = await _tool_handler("search_products", {})
    assert "out of credits" in result[0].text.lower()
    assert "billing" in result[0].text.lower() or "top up" in result[0].text.lower()


@pytest.mark.asyncio
async def test_tool_without_login_returns_error(isolated_config_path):
    from actorio_cli.mcp_server import _tool_handler
    result = await _tool_handler("search_products", {})
    assert "login" in result[0].text.lower()


@pytest.mark.asyncio
async def test_unknown_tool_returns_error(isolated_config_path):
    save_config(Config(base_url="https://a", token="t", token_label="l"))
    from actorio_cli.mcp_server import _tool_handler
    result = await _tool_handler("nonexistent_tool", {})
    assert "unknown" in result[0].text.lower()


@pytest.mark.asyncio
async def test_search_returns_rows_for_one_credit(isolated_config_path):
    """A stdio search returns rows and costs 1 credit; nothing else is made."""
    save_config(Config(base_url="https://a", token="t", token_label="l"))
    from actorio_cli.mcp_server import _tool_handler

    with patch("actorio_cli.mcp_server.Client") as mock_cls:
        client = MagicMock()
        client.search.return_value = {
            "results": [{"id": 1}, {"id": 2}, {"id": 3}],
            "pagination": {"page": 1, "per_page": 20, "total": 3, "has_more": False},
        }
        client.last_credits = {"cost": 1, "remaining": 999, "reset": "x", "warning": None}
        mock_cls.return_value = client
        result = await _tool_handler("search_products", {"query": "rare-item"})

    parsed = json.loads(result[0].text)
    assert "_export" not in parsed
    assert parsed["_meta"]["credits"]["cost"] == 1


@pytest.fixture
def authenticated_http_context():
    """Simulates what AuthContextMiddleware does for a real OAuth-verified
    request — sets the same contextvar _tool_handler's get_access_token()
    reads, with a fake per-caller access token (as if issued via the OAuth
    flow in oauth_provider.py)."""
    from mcp.server.auth.middleware.auth_context import auth_context_var
    from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
    from mcp.server.auth.provider import AccessToken

    access_token = AccessToken(token="act_test123", client_id="client-abc", scopes=[], subject="42")
    reset_token = auth_context_var.set(AuthenticatedUser(access_token))
    try:
        yield access_token
    finally:
        auth_context_var.reset(reset_token)


@pytest.mark.asyncio
async def test_http_transport_rejects_unauthenticated_call(isolated_config_path):
    """PUBLIC_BASE_URL set (HTTP transport) but no access token in context
    (RequireAuthMiddleware would normally have rejected this before it ever
    reached here) — _tool_handler must not fall back to any shared config."""
    import actorio_cli.mcp_server as mcp_server
    mcp_server.PUBLIC_BASE_URL = "https://example.ngrok-free.app"
    try:
        result = await mcp_server._tool_handler("get_usage", {})
    finally:
        mcp_server.PUBLIC_BASE_URL = None
    assert "not authenticated" in result[0].text.lower()


@pytest.mark.asyncio
async def test_get_usage_tool(isolated_config_path):
    save_config(Config(base_url="https://a", token="t", token_label="l"))
    from actorio_cli.mcp_server import _tool_handler
    with patch("actorio_cli.mcp_server.Client") as mock_cls:
        client = MagicMock()
        client.usage.return_value = {"monthly_included": 2000, "effective_remaining": 1500}
        mock_cls.return_value = client
        result = await _tool_handler("get_usage", {})
    parsed = json.loads(result[0].text)
    assert parsed["effective_remaining"] == 1500


@pytest.mark.asyncio
async def test_all_tools_have_schemas(isolated_config_path):
    from actorio_cli.mcp_server import TOOLS
    names = {t.name for t in TOOLS}
    assert names == {
        "search_products", "search_favorites", "search_amazon",
        "get_usage",
    }
    products = next(t for t in TOOLS if t.name == "search_products")
    props = products.inputSchema["properties"]
    for key in ("roi_min", "profit_month_max", "missing_fba", "category", "sort",
                "exclude_multipack", "exclude_variations",
                "exclude_hazmat", "exclude_suppressed_buybox"):
        assert key in props, f"missing {key}"


def test_stdio_tool_descriptions_say_search_costs_credit():
    """Over stdio the description must not claim searches are free — agents
    plan credit spend from it, and stdio searches cost 1 credit."""
    from actorio_cli.mcp_server import TOOLS

    products = next(t for t in TOOLS if t.name == "search_products")
    assert "FREE" not in products.description
    assert "1 credit" in products.description
    favorites = next(t for t in TOOLS if t.name == "search_favorites")
    assert "FREE" not in favorites.description


def test_exclude_flag_aliases_map_to_api_params():
    """exclude_* tool args map to the webapp filterset's param names; the
    old un-prefixed names still work for backward compatibility."""
    from actorio_cli.mcp_server import _to_query_params

    assert _to_query_params({"exclude_multipack": True}) == {"multipack": "true"}
    assert _to_query_params({"multipack": True}) == {"multipack": "true"}
    assert _to_query_params(
        {"exclude_variations": True, "exclude_hazmat": True}
    ) == {"variations": "true", "hazmat": "true"}
    # prefixed wins over legacy when both are present
    assert _to_query_params(
        {"multipack": True, "exclude_multipack": False}
    ) == {}


# ---------------------------------------------------------------------------
# HTTP transport search paths — exercises the PUBLIC_BASE_URL branch for
# search tools, ensuring the OAuth access token is used
# against DJANGO_BASE_URL for every tool call.
# ---------------------------------------------------------------------------

@pytest.fixture
def http_context():
    """Sets PUBLIC_BASE_URL + DJANGO_BASE_URL to simulate HTTP transport."""
    import actorio_cli.mcp_server as mcp_server

    mcp_server.PUBLIC_BASE_URL = "https://example.ngrok-free.app"
    mcp_server.DJANGO_BASE_URL = "https://app.actorio.example"
    try:
        yield
    finally:
        mcp_server.PUBLIC_BASE_URL = None
        mcp_server.DJANGO_BASE_URL = None


@pytest.fixture
def http_auth_context():
    """Simulates an OAuth-verified HTTP request context (same pattern as
    authenticated_http_context above)."""
    from mcp.server.auth.middleware.auth_context import auth_context_var
    from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
    from mcp.server.auth.provider import AccessToken

    access_token = AccessToken(
        token="act_http_test", client_id="client-xyz", scopes=[], subject="99"
    )
    reset_token = auth_context_var.set(AuthenticatedUser(access_token))
    try:
        yield access_token
    finally:
        auth_context_var.reset(reset_token)


@pytest.mark.asyncio
async def test_http_transport_get_usage(isolated_config_path, http_context, http_auth_context):
    """get_usage over HTTP transport — same OAuth token path as search."""
    import actorio_cli.mcp_server as mcp_server

    with patch("actorio_cli.mcp_server.Client") as mock_cls:
        client = MagicMock()
        client.usage.return_value = {"effective_remaining": 1234}
        mock_cls.return_value = client
        result = await mcp_server._tool_handler("get_usage", {})

    mock_cls.assert_called_once_with(
        base_url="https://app.actorio.example", token="act_http_test"
    )
    parsed = json.loads(result[0].text)
    assert parsed["effective_remaining"] == 1234


# ---------------------------------------------------------------------------
# Error handling — every ApiError code path, not just out_of_credits.
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_tool_upgrade_required_message(isolated_config_path):
    save_config(Config(base_url="https://a", token="t", token_label="l"))
    from actorio_cli.client import ApiError
    from actorio_cli.mcp_server import _tool_handler

    with patch("actorio_cli.mcp_server.Client") as mock_cls:
        client = MagicMock()
        client.search.side_effect = ApiError(
            code="upgrade_required", message="Needs Pro plan", status=402
        )
        mock_cls.return_value = client
        result = await _tool_handler("search_products", {})
    assert "upgrade required" in result[0].text.lower()
    assert "pro plan" in result[0].text.lower()


@pytest.mark.asyncio
async def test_tool_generic_api_error(isolated_config_path):
    save_config(Config(base_url="https://a", token="t", token_label="l"))
    from actorio_cli.client import ApiError
    from actorio_cli.mcp_server import _tool_handler

    with patch("actorio_cli.mcp_server.Client") as mock_cls:
        client = MagicMock()
        client.search.side_effect = ApiError(
            code="internal_error", message="Backend is down", status=500
        )
        mock_cls.return_value = client
        result = await _tool_handler("search_products", {})
    assert "internal_error" in result[0].text
    assert "Backend is down" in result[0].text


@pytest.mark.asyncio
async def test_out_of_credits_over_http(
    isolated_config_path, http_context, http_auth_context
):
    """Over HTTP, out_of_credits is surfaced, not swallowed."""
    import actorio_cli.mcp_server as mcp_server
    from actorio_cli.client import ApiError

    with patch("actorio_cli.mcp_server.Client") as mock_cls:
        client = MagicMock()
        client.open_sheet.side_effect = ApiError(
            code="out_of_credits", message="0 credits left", status=402
        )
        mock_cls.return_value = client
        result = await mcp_server._tool_handler(
            "search_products", {"query": "lego"}
        )

    assert result.isError
    assert "out of credits" in result.content[0].text.lower()


@pytest.mark.asyncio
async def test_get_usage_api_error(isolated_config_path):
    save_config(Config(base_url="https://a", token="t", token_label="l"))
    from actorio_cli.client import ApiError
    from actorio_cli.mcp_server import _tool_handler

    with patch("actorio_cli.mcp_server.Client") as mock_cls:
        client = MagicMock()
        client.usage.side_effect = ApiError(
            code="unauthorized", message="Token revoked", status=401
        )
        mock_cls.return_value = client
        result = await _tool_handler("get_usage", {})
    assert "unauthorized" in result[0].text.lower()


# ---------------------------------------------------------------------------
# make_server — server metadata and decorator wiring.
# ---------------------------------------------------------------------------


def test_make_server_metadata():
    """Server name, version, website_url, and icons are set correctly."""
    from actorio_cli.mcp_server import make_server

    server = make_server()
    assert server.name == "actorio"
    assert server.version == "0.1.0"
    assert server.instructions is None  # not set
    assert server.website_url == "https://actorio.com"
    assert len(server.icons) == 1
    icon = server.icons[0]
    assert "favicon.ico" in icon.src
    assert "16x16" in icon.sizes
    assert "32x32" in icon.sizes


@pytest.mark.asyncio
async def test_make_server_list_tools():
    """The list_tools decorator registers a handler that returns all TOOLS."""
    from mcp.types import ListToolsRequest
    from actorio_cli.mcp_server import make_server, TOOLS

    server = make_server()
    handler = server.request_handlers[ListToolsRequest]
    result = await handler(ListToolsRequest(method="tools/list"))
    # result is a ServerResult (pydantic model) wrapping ListToolsResult in .root
    assert result.root.tools == TOOLS


# ---------------------------------------------------------------------------
# Query param mapping — _to_query_params edge cases.
# ---------------------------------------------------------------------------


def test_to_query_params_remaps_query_to_keywords():
    from actorio_cli.mcp_server import _to_query_params

    params = _to_query_params({"query": "lego set", "country": "DE"})
    assert "query" not in params
    assert params["keywords"] == "lego set"
    assert params["country"] == "DE"


def test_to_query_params_handles_empty_and_none():
    from actorio_cli.mcp_server import _to_query_params

    assert _to_query_params({}) == {}
    assert _to_query_params(None) == {}


# ---------------------------------------------------------------------------
# build_http_app — additional OAuth wiring tests.
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _mcp_internal_secret(monkeypatch):
    """All build_http_app tests need MCP_OAUTH_INTERNAL_SECRET set in the env."""
    monkeypatch.setenv("MCP_OAUTH_INTERNAL_SECRET", "test-secret")


def test_build_http_app_sets_module_globals():
    """build_http_app must set PUBLIC_BASE_URL and DJANGO_BASE_URL so
    _tool_handler picks them up."""
    import actorio_cli.mcp_server as mcp_server

    try:
        app = mcp_server.build_http_app(
            host="127.0.0.1",
            port=9999,
            public_url="https://my-ngrok.ngrok-free.app",
            api_base_url="https://api.actorio.com",
        )
        assert mcp_server.PUBLIC_BASE_URL == "https://my-ngrok.ngrok-free.app"
        assert mcp_server.DJANGO_BASE_URL == "https://api.actorio.com"
    finally:
        mcp_server.PUBLIC_BASE_URL = None
        mcp_server.DJANGO_BASE_URL = None


def test_build_http_app_defaults_api_base_url():
    """Without api_base_url, defaults to http://127.0.0.1:9000."""
    import actorio_cli.mcp_server as mcp_server

    try:
        app = mcp_server.build_http_app(host="127.0.0.1", port=8888)
        assert mcp_server.DJANGO_BASE_URL == "http://127.0.0.1:9000"
    finally:
        mcp_server.PUBLIC_BASE_URL = None
        mcp_server.DJANGO_BASE_URL = None


def test_build_http_app_missing_secret_raises(monkeypatch):
    """build_http_app must raise if MCP_OAUTH_INTERNAL_SECRET is unset."""
    import actorio_cli.mcp_server as mcp_server

    monkeypatch.delenv("MCP_OAUTH_INTERNAL_SECRET", raising=False)
    with pytest.raises(RuntimeError, match="MCP_OAUTH_INTERNAL_SECRET"):
        mcp_server.build_http_app()


def test_build_http_app_well_known_endpoints_exist():
    """All expected OAuth well-known + MCP routes are mounted."""
    from starlette.testclient import TestClient
    import actorio_cli.mcp_server as mcp_server

    try:
        app = mcp_server.build_http_app(
            public_url="https://example.ngrok-free.app",
            api_base_url="https://api.example.com",
        )
        with TestClient(app) as client:
            # OAuth authorization server metadata
            resp = client.get("/.well-known/oauth-authorization-server")
            assert resp.status_code == 200
            # Protected resource metadata
            resp = client.get("/.well-known/oauth-protected-resource/mcp")
            assert resp.status_code == 200
    finally:
        mcp_server.PUBLIC_BASE_URL = None
        mcp_server.DJANGO_BASE_URL = None


def test_build_http_app_revocation_endpoint_exists():
    """The revocation endpoint is mounted and rejects unauthenticated calls
    (it requires a valid bearer token, not an internal secret — our
    internal_secret header is only for the /oauth/internal/... backend calls)."""
    from starlette.testclient import TestClient
    import actorio_cli.mcp_server as mcp_server

    try:
        app = mcp_server.build_http_app(
            public_url="https://example.ngrok-free.app",
            api_base_url="https://api.example.com",
        )
        with TestClient(app) as client:
            resp = client.post("/revoke", json={"token": "x"})
            # 401 because no bearer token; proves the endpoint exists and is
            # protected, not that it's broken.
            assert resp.status_code == 401
    finally:
        mcp_server.PUBLIC_BASE_URL = None
        mcp_server.DJANGO_BASE_URL = None


# ---------------------------------------------------------------------------
# Tool schema validation — ensure all tool schemas are valid JSON Schema.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "tool_name,required_keys",
    [
        ("search_products", []),
        ("search_favorites", []),
        ("search_amazon", []),
        ("get_usage", []),
    ],
)
def test_tool_schema_required_fields(tool_name, required_keys):
    """Each tool declares the correct required fields in its inputSchema."""
    from actorio_cli.mcp_server import TOOLS

    tool = next(t for t in TOOLS if t.name == tool_name)
    assert tool.inputSchema.get("required", []) == required_keys


def test_get_usage_schema_is_minimal():
    """get_usage has no required params and no filter properties."""
    from actorio_cli.mcp_server import TOOLS

    usage = next(t for t in TOOLS if t.name == "get_usage")
    assert usage.inputSchema == {"type": "object", "properties": {}}


def test_all_search_tools_have_pagination_props():
    """Every search tool exposes limit/offset for pagination."""
    from actorio_cli.mcp_server import TOOLS

    for tool in TOOLS:
        if tool.name == "get_usage":
            continue
        props = tool.inputSchema["properties"]
        assert "limit" in props, f"{tool.name} missing limit"
        assert "offset" in props, f"{tool.name} missing offset"


@pytest.mark.parametrize("http", [True, False])
def test_every_tool_has_a_display_title(http):
    """Claude's connector directory rejects tools without one."""
    from actorio_cli.mcp_server import _build_tools

    titles = [tool.title for tool in _build_tools(http)]
    assert all(titles) and len(set(titles)) == len(titles)


def test_tool_annotations_read_only():
    """Every stdio tool is readOnlyHint=True."""
    from actorio_cli.mcp_server import TOOLS

    for tool in TOOLS:
        assert tool.annotations is not None, f"{tool.name} missing annotations"
        assert tool.annotations.readOnlyHint is True, tool.name


# ---------------------------------------------------------------------------
# Search param round-trip — filter params reach the client correctly.
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_search_passes_range_filters(isolated_config_path):
    save_config(Config(base_url="https://a", token="t", token_label="l"))
    from actorio_cli.mcp_server import _tool_handler

    with patch("actorio_cli.mcp_server.Client") as mock_cls:
        client = MagicMock()
        client.search.return_value = {
            "results": [],
            "pagination": {"page": 1, "per_page": 20, "total": 0, "has_more": False},
        }
        client.last_credits = None
        mock_cls.return_value = client
        await _tool_handler(
            "search_products",
            {
                "roi_min": 30,
                "profit_min": 5.5,
                "price_max": 100,
                "sales_month_min": 50,
            },
        )

    params = client.search.call_args.args[1]
    assert params["roi_min"] == 30
    assert params["profit_min"] == 5.5
    assert params["price_max"] == 100
    assert params["sales_month_min"] == 50


@pytest.mark.asyncio
async def test_search_passes_boolean_filters(isolated_config_path):
    save_config(Config(base_url="https://a", token="t", token_label="l"))
    from actorio_cli.mcp_server import _tool_handler

    with patch("actorio_cli.mcp_server.Client") as mock_cls:
        client = MagicMock()
        client.search.return_value = {
            "results": [],
            "pagination": {"page": 1, "per_page": 20, "total": 0, "has_more": False},
        }
        client.last_credits = None
        mock_cls.return_value = client
        await _tool_handler(
            "search_products",
            {"missing_fba": True, "multipack": True, "hazmat": True},
        )

    params = client.search.call_args.args[1]
    assert params["missing_fba"] == "true"
    assert params["multipack"] == "true"
    assert params["hazmat"] == "true"


@pytest.mark.asyncio
async def test_search_passes_array_filters(isolated_config_path):
    save_config(Config(base_url="https://a", token="t", token_label="l"))
    from actorio_cli.mcp_server import _tool_handler

    with patch("actorio_cli.mcp_server.Client") as mock_cls:
        client = MagicMock()
        client.search.return_value = {
            "results": [],
            "pagination": {"page": 1, "per_page": 20, "total": 0, "has_more": False},
        }
        client.last_credits = None
        mock_cls.return_value = client
        await _tool_handler(
            "search_products",
            {"size": ["LGT_ENV", "STD_ENV"], "category": ["toys", "games"]},
        )

    params = client.search.call_args.args[1]
    assert params["size"] == ["LGT_ENV", "STD_ENV"]
    assert params["category"] == ["toys", "games"]


@pytest.mark.asyncio
async def test_search_amazon_tool(isolated_config_path):
    save_config(Config(base_url="https://a", token="t", token_label="l"))
    from actorio_cli.mcp_server import _tool_handler

    with patch("actorio_cli.mcp_server.Client") as mock_cls:
        client = MagicMock()
        client.search.return_value = {
            "results": [],
            "pagination": {"page": 1, "per_page": 20, "total": 0, "has_more": False},
        }
        client.last_credits = None
        mock_cls.return_value = client
        result = await _tool_handler(
            "search_amazon",
            {"marketplace": "DE", "store": "amazon.de", "roi_min": 10},
        )

    assert client.search.call_args.args[0] == "amazon"
    params = client.search.call_args.args[1]
    assert params["marketplace"] == "DE"
    assert params["store"] == "amazon.de"
    assert params["roi_min"] == 10
    parsed = json.loads(result[0].text)
    assert "results" in parsed


@pytest.mark.asyncio
async def test_search_favorites_tool(isolated_config_path):
    save_config(Config(base_url="https://a", token="t", token_label="l"))
    from actorio_cli.mcp_server import _tool_handler

    with patch("actorio_cli.mcp_server.Client") as mock_cls:
        client = MagicMock()
        client.search.return_value = {
            "results": [],
            "pagination": {"page": 1, "per_page": 20, "total": 0, "has_more": False},
        }
        client.last_credits = None
        mock_cls.return_value = client
        result = await _tool_handler("search_favorites", {"country": "GB"})

    assert client.search.call_args.args[0] == "favorites"
    parsed = json.loads(result[0].text)
    assert "results" in parsed


@pytest.mark.asyncio
async def test_search_limit_offset_stripped_from_params(isolated_config_path):
    """limit/offset control pagination (passed to client.search as kwargs),
    not API-level filter params."""
    save_config(Config(base_url="https://a", token="t", token_label="l"))
    from actorio_cli.mcp_server import _tool_handler

    with patch("actorio_cli.mcp_server.Client") as mock_cls:
        client = MagicMock()
        client.search.return_value = {
            "results": [],
            "pagination": {"page": 1, "per_page": 20, "total": 0, "has_more": False},
        }
        client.last_credits = None
        mock_cls.return_value = client
        await _tool_handler("search_products", {"limit": 50, "offset": 100, "query": "test"})

    call = client.search.call_args
    # limit/offset go as kwargs, not in the params dict
    assert call.kwargs["limit"] == 50
    assert call.kwargs["offset"] == 100
    params = call.args[1]
    assert "limit" not in params
    assert "offset" not in params
    assert params["keywords"] == "test"


# ---------------------------------------------------------------------------
# Truncation resilience. ChatGPT truncates large tool results, and a
# full-fidelity product row is ~5KB (186 fields) so a 10-result page runs
# ~50KB. Whatever json.dumps emits last is what the model never reads, so
# credits and the paging hint have to lead the payload, not trail it.
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_meta_precedes_bulky_results_in_payload(isolated_config_path):
    save_config(Config(base_url="https://a", token="t", token_label="l"))
    from actorio_cli.mcp_server import _tool_handler
    with patch("actorio_cli.mcp_server.Client") as mock_cls:
        client = MagicMock()
        client.search.return_value = {
            "results": [{"padding": "x" * 5000} for _ in range(10)],
            "pagination": {"total": 10, "limit": 10, "offset": 0},
        }
        client.last_credits = {"cost": 1, "remaining": 999, "reset": "x", "warning": None}
        mock_cls.return_value = client
        result = await _tool_handler("search_products", {})
    text = result[0].text
    assert text.index('"_meta"') < text.index('"results"')
    # and it survives a hard truncation of the tail
    assert '"_meta"' in text[:2000]


@pytest.mark.asyncio
async def test_paging_hint_when_more_matches_than_shown(isolated_config_path):
    save_config(Config(base_url="https://a", token="t", token_label="l"))
    from actorio_cli.mcp_server import _tool_handler
    with patch("actorio_cli.mcp_server.Client") as mock_cls:
        client = MagicMock()
        client.search.return_value = {
            "results": [{"a": 1} for _ in range(10)],
            "pagination": {"total": 1675, "limit": 10, "offset": 0},
        }
        client.last_credits = None
        mock_cls.return_value = client
        result = await _tool_handler("search_products", {})
    text = result[0].text
    parsed = json.loads(text)
    hint = parsed["_hint"]
    assert "1675" in hint
    assert "offset=10" in hint               # next page, not a file
    assert "export" not in hint.lower()
    assert "search_products" in hint          # names the tool to call again
    assert text.index('"_hint"') < text.index('"results"')


@pytest.mark.asyncio
async def test_no_paging_hint_when_all_matches_shown(isolated_config_path):
    save_config(Config(base_url="https://a", token="t", token_label="l"))
    from actorio_cli.mcp_server import _tool_handler
    with patch("actorio_cli.mcp_server.Client") as mock_cls:
        client = MagicMock()
        client.search.return_value = {
            "results": [{"a": 1} for _ in range(3)],
            "pagination": {"total": 3, "limit": 10, "offset": 0},
        }
        client.last_credits = None
        mock_cls.return_value = client
        result = await _tool_handler("search_products", {})
    assert "_hint" not in json.loads(result[0].text)


@pytest.mark.asyncio
async def test_reverse_lookup_tool_removed(isolated_config_path):
    """Reverse search runs in the webapp frontend only (issue #1)."""
    save_config(Config(base_url="https://a", token="t", token_label="l"))
    from actorio_cli.mcp_server import TOOLS, _build_tools, _tool_handler
    assert "reverse_lookup" not in {t.name for t in TOOLS}
    assert "reverse_lookup" not in {t.name for t in _build_tools(http=True)}
    with patch("actorio_cli.mcp_server.Client"):
        result = await _tool_handler("reverse_lookup", {"asins": "B000000001"})
    assert "Unknown tool" in result[0].text


# ---------------------------------------------------------------------------
# No exports (#10). Results are read in chat only; hosts holding an older
# tool list must not get a file or be charged for asking for one.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("http", [True, False])
def test_no_tool_offers_an_export(http):
    from actorio_cli.mcp_server import _build_tools

    for tool in _build_tools(http):
        assert tool.name != "export_results"
        props = tool.inputSchema.get("properties", {})
        assert "export_format" not in props, tool.name
        assert "buy_quote_id" not in props, tool.name
        assert "export" not in tool.description.lower(), tool.name


@pytest.mark.asyncio
async def test_export_results_is_an_unknown_tool(isolated_config_path):
    save_config(Config(base_url="https://a", token="t", token_label="l"))
    from actorio_cli.mcp_server import _tool_handler
    with patch("actorio_cli.mcp_server.Client") as mock_cls:
        client = MagicMock()
        mock_cls.return_value = client
        result = await _tool_handler("export_results", {"quote_id": "q"})
    assert "unknown tool" in result[0].text.lower()
    assert client.method_calls == []


@pytest.mark.asyncio
async def test_old_buy_quote_id_is_refused_without_charging(
    isolated_config_path, http_context, authenticated_http_context
):
    import actorio_cli.mcp_server as mcp_server
    with patch("actorio_cli.mcp_server.Client") as mock_cls:
        client = MagicMock()
        mock_cls.return_value = client
        result = await mcp_server._tool_handler(
            "search_products", {"buy_quote_id": "q42"}
        )
    assert result.isError
    assert client.method_calls == []          # no search, no sheet, no charge


@pytest.mark.asyncio
async def test_old_export_format_is_ignored_over_stdio(isolated_config_path):
    save_config(Config(base_url="https://a", token="t", token_label="l"))
    from actorio_cli.mcp_server import _tool_handler
    with patch("actorio_cli.mcp_server.Client") as mock_cls:
        client = MagicMock()
        client.search.return_value = {"results": [], "pagination": {"total": 0}}
        client.last_credits = None
        mock_cls.return_value = client
        result = await _tool_handler(
            "search_products", {"query": "lego", "export_format": "csv"}
        )
    params = client.search.call_args.args[1]
    assert "export_format" not in params and "_export" not in params
    assert "_export" not in json.loads(result[0].text)
