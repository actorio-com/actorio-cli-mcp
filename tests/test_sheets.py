"""Sheets over the HTTP transport: tools, results and the in-chat view."""
import json
from unittest.mock import MagicMock, patch

import httpx
import pytest
import respx
from mcp import types

import actorio_cli.mcp_server as mcp_server
from actorio_cli import sheets
from actorio_cli.client import ApiError, Client

PUBLIC = "https://mcp.example"
CREDITS = {"cost": 1, "remaining": 41, "reset": "x", "warning": None}


@pytest.fixture
def http(monkeypatch):
    """HTTP transport with an authenticated caller and a stubbed API client."""
    from mcp.server.auth.middleware.auth_context import auth_context_var
    from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
    from mcp.server.auth.provider import AccessToken

    monkeypatch.setattr(mcp_server, "PUBLIC_BASE_URL", PUBLIC)
    monkeypatch.setattr(mcp_server, "DJANGO_BASE_URL", "http://127.0.0.1:9000")
    reset = auth_context_var.set(AuthenticatedUser(
        AccessToken(token="act_x", client_id="c", scopes=[], subject="1")))
    with patch("actorio_cli.mcp_server.Client") as cls:
        client = cls.return_value = MagicMock()
        client.last_credits = CREDITS
        client.cls = cls
        yield client
    auth_context_var.reset(reset)


def opened(**extra):
    row = {
        "title": "Lego " + "x" * 80, "store": "Toy Store", "country": "DE",
        "price": 12.5, "currency": "EUR", "max_profit": 4.5, "max_roi": 36,
        "total_profit_month": 90, "total_sales_30_days": 20,
        "asin": "B000000001", "upc": "4006380000013", "url": "https://x.example/" + "p" * 120,
    }
    return {
        "sheet": {"id": "sh1", "kind": "products", "rows": 2500, "total_matches": 9000,
                  "truncated": True, "created_at": "2026-12-16T10:00:00+00:00",
                  "expires_at": "2026-12-23T10:00:00+00:00", "columns": []},
        "rows": [row] * 20, "summary": {"total": 9000, "roi_avg": 21.5},
        "credits_charged": 1, "reused": False, **extra,
    }


async def call(name, args):
    result = await mcp_server._tool_handler(name, args)
    return result, json.loads(result.content[0].text)


async def test_search_opens_a_sheet_without_asking(http):
    http.open_sheet.return_value = opened()
    result, out = await call("search_products", {"query": "lego", "exclude_multipack": True})
    http.cls.assert_called_once_with(base_url="http://127.0.0.1:9000", token="act_x")
    http.open_sheet.assert_called_once_with(
        "products", {"keywords": "lego", "multipack": "true"}, refresh=False)
    assert out["sheet_id"] == "sh1" and len(out["top_rows"]) == 20
    assert out["_meta"]["credits"]["remaining"] == 41
    assert "query_sheet" in out["_hint"] and "first 2500 of 9000" in out["_hint"]
    assert result.structuredContent["sheet_id"] == "sh1"
    assert result.structuredContent["credits_remaining"] == 41


async def test_search_result_stays_far_below_host_limits(http):
    http.open_sheet.return_value = opened()
    result, _ = await call("search_products", {})
    assert len(result.model_dump_json()) < 20_000


async def test_arguments_from_an_older_tool_list_still_work(http):
    http.open_sheet.return_value = opened()
    await call("search_favorites", {"limit": 5, "offset": 40, "export_format": "csv"})
    http.open_sheet.assert_called_once_with("favorites", {}, refresh=False)


async def test_refresh_is_passed_on(http):
    http.open_sheet.return_value = opened()
    await call("search_amazon", {"refresh": True})
    http.open_sheet.assert_called_once_with("amazon", {}, refresh=True)


@pytest.mark.parametrize("data, expected", [
    ({"reason": "out_of_credits", "purchase_url": "https://buy.example"}, "https://buy.example"),
    ({"reason": "upgrade_required"}, "higher plan"),
])
async def test_unopened_sheet_explains_why(http, data, expected):
    http.open_sheet.return_value = {
        "sheet": None, "summary": {"total": 30}, "teaser": [{"price": 9}], **data}
    result, out = await call("search_products", {})
    assert expected in out["_hint"] and "sheet_id" not in out
    assert result.structuredContent["reason"] == data["reason"]


async def test_no_matches_is_free(http):
    http.open_sheet.return_value = {"sheet": None, "summary": {"total": 0}, "credits_charged": 0}
    _, out = await call("search_products", {})
    assert "free" in out["_hint"]


async def test_query_sheet(http):
    http.query_sheet.return_value = {"matched": 3, "rows": [{"asin": "B1"}]}
    spec = {"filters": [{"column": "price", "op": "lt", "value": 30}], "sort": "-max_roi"}
    result, out = await call("query_sheet", {"sheet_id": "sh1", **spec})
    http.query_sheet.assert_called_once_with("sh1", spec)
    assert out["matched"] == 3 and result.structuredContent == out


async def test_sheet_errors_are_marked_as_errors(http):
    http.query_sheet.side_effect = ApiError("sheet_not_found", "Run the search again", 404)
    result = await mcp_server._tool_handler("query_sheet", {"sheet_id": "gone"})
    assert result.isError and "Run the search again" in result.content[0].text
    assert (await mcp_server._tool_handler("query_sheet", {})).isError


@pytest.mark.parametrize("api_url", [
    "http://127.0.0.1:9000/cli/v1/exports/tok/a.csv",
    "https://api-dev.example/cli/v1/exports/tok/a.csv",
])
async def test_download_link_uses_the_origin_the_view_may_contact(http, api_url):
    http.download_sheet.return_value = {"download_url": api_url, "filename": "a.csv", "rows": 3}
    _, out = await call("download_sheet", {"sheet_id": "sh1", "format": "xlsx"})
    http.download_sheet.assert_called_once_with("sh1", export_format="xlsx")
    assert out["download_url"] == f"{PUBLIC}/cli/v1/exports/tok/a.csv"
    assert sheets.resource_meta(PUBLIC)["ui"]["csp"]["connectDomains"] == [PUBLIC]


async def test_download_states_its_price_and_what_was_charged(http):
    http.download_sheet.return_value = {
        "download_url": "https://a/x.csv", "filename": "x.csv", "rows": 1200,
        "credits_charged": 3}
    _, out = await call("download_sheet", {"sheet_id": "sh1"})
    assert out["credits_charged"] == 3
    tool = next(t for t in sheets.build_tools() if t.name == "download_sheet")
    assert "1 credit per 500 rows" in tool.description
    assert "Free." not in tool.description


async def test_old_quotes_can_still_be_redeemed(http):
    http.redeem_quote.return_value = {
        "download_url": "http://127.0.0.1:9000/x.csv", "filename": "x.csv", "rows": 1, "bytes": 9}
    await mcp_server._tool_handler("export_results", {"quote_id": "q"})
    await mcp_server._tool_handler("search_products", {"buy_quote_id": "q"})
    assert http.redeem_quote.call_count == 2
    http.open_sheet.assert_not_called()


# --- what hosts see ------------------------------------------------------

async def ask(server, request):
    return (await server.request_handlers[type(request)](request)).root


async def test_tool_list_over_http(http):
    server = mcp_server.make_server()
    tools = {t.name: t for t in (await ask(server, types.ListToolsRequest())).tools}
    assert set(tools) == {
        "search_products", "search_favorites", "search_amazon",
        "query_sheet", "download_sheet", "sheet_page", "get_usage",
    }
    for name in ("search_products", "search_favorites", "search_amazon"):
        dumped = tools[name].model_dump(by_alias=True)
        assert dumped["_meta"]["ui"]["resourceUri"] == sheets.VIEW_URI
        assert "1 credit" in tools[name].description
        assert not {"buy_quote_id", "limit", "export_format"} & set(
            tools[name].inputSchema["properties"])
    assert tools["sheet_page"].model_dump(by_alias=True)["_meta"]["ui"]["visibility"] == ["app"]
    assert all(t.annotations.readOnlyHint for t in tools.values())


async def test_view_resource(http):
    server = mcp_server.make_server()
    listed = (await ask(server, types.ListResourcesRequest())).resources
    assert [str(r.uri) for r in listed] == [sheets.VIEW_URI]

    async def read(uri):
        request = types.ReadResourceRequest(params=types.ReadResourceRequestParams(uri=uri))
        return (await ask(server, request)).contents[0].model_dump(by_alias=True)

    # a host may still hold the previous version's URI
    for uri in (sheets.VIEW_URI, "ui://actorio/sheet-00000000.html"):
        content = await read(uri)
        assert content["mimeType"] == "text/html;profile=mcp-app"
        assert content["_meta"]["ui"]["csp"]["connectDomains"] == [PUBLIC]
        assert content["text"].startswith("<!DOCTYPE html>")
    with pytest.raises(ValueError):
        await read("ui://actorio/other.html")


def test_view_is_self_contained():
    """Hosts block every origin we don't declare."""
    for needle in ("src=", "@import", "<link", "innerHTML"):
        assert needle not in sheets.VIEW_HTML
    # sandboxes without allow-forms drop submit events silently
    assert "<form id" not in sheets.VIEW_HTML


async def test_stdio_has_no_sheets():
    server = mcp_server.make_server()
    assert types.ListResourcesRequest not in server.request_handlers
    names = {t.name for t in (await ask(server, types.ListToolsRequest())).tools}
    assert "query_sheet" not in names and "export_results" in names
    assert all("_meta" not in t.model_dump(by_alias=True, exclude_none=True) for t in mcp_server.TOOLS)


# --- API client ----------------------------------------------------------

@respx.mock
def test_client_calls():
    client = Client(base_url="https://api.example", token="t")
    route = respx.post("https://api.example/cli/v1/sheets").mock(return_value=httpx.Response(
        200, json={"sheet": None}, headers={"X-Credits-Cost": "0", "X-Credits-Remaining": "7"}))
    client.open_sheet("products", {"store": ["A", "B"]}, refresh=True)
    assert json.loads(route.calls[0].request.content) == {
        "kind": "products", "params": {"store": ["A", "B"]}, "refresh": True}
    assert client.last_credits["remaining"] == 7
    # an id from a model can't redirect the request elsewhere
    escaped = respx.post("https://api.example/cli/v1/sheets/..%2Fme/query").mock(
        return_value=httpx.Response(404, json={"error": {"code": "sheet_not_found", "message": "m"}}))
    with pytest.raises(ApiError):
        client.query_sheet("../me", {})
    assert escaped.called
