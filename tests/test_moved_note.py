"""Users still on clitest.actorio.com are told to switch; nobody else is."""
import json
from unittest.mock import patch

import pytest
from mcp.types import CallToolRequest, CallToolRequestParams, CallToolResult, TextContent

import actorio_cli.mcp_server as mcp_server
from actorio_cli.config import Config, is_test_site, save_config

OLD, NEW = "https://clitest.actorio.com", "https://ai.actorio.com"


async def call(monkeypatch, answer, public_url=None):
    """A tool call through the real MCP server, with the tool's answer stubbed."""
    async def handler(name, arguments):
        return answer

    monkeypatch.setattr(mcp_server, "PUBLIC_BASE_URL", public_url)
    monkeypatch.setattr(mcp_server, "_tool_handler", handler)
    server = mcp_server.make_server()
    request = CallToolRequest(
        method="tools/call",
        params=CallToolRequestParams(name="get_usage", arguments={}),
    )
    return (await server.request_handlers[CallToolRequest](request)).root


def text(value="{}"):
    return TextContent(type="text", text=value)


@pytest.mark.parametrize("url,expected", [
    (OLD, True), (OLD + "/", True), (NEW, False), ("http://127.0.0.1:8011", False),
    ("https://clitest.actorio.com.example.com", False), (None, False), ("", False),
])
def test_is_test_site(url, expected):
    assert is_test_site(url) is expected


@pytest.mark.asyncio
@pytest.mark.parametrize("answer", [
    lambda: [text('{"a": 1}')],
    lambda: CallToolResult(content=[text('{"a": 1}')], structuredContent={"a": 1}),
])
async def test_old_connector_gets_the_note_after_the_answer(monkeypatch, answer):
    result = await call(monkeypatch, answer(), OLD)
    assert json.loads(result.content[0].text) == {"a": 1}  # what the sheet view parses
    assert len(result.content) == 2
    note = result.content[1].text
    assert f"{NEW}/mcp" in note and "31 January 2027" in note


@pytest.mark.asyncio
async def test_errors_on_the_old_connector_carry_the_note_too(monkeypatch):
    result = await call(monkeypatch, mcp_server._error_result("Error: x"), OLD)
    assert result.isError and len(result.content) == 2


@pytest.mark.asyncio
async def test_production_connector_has_no_note(monkeypatch):
    # A login saved on the server's own disk must not matter to a connector.
    with patch.object(mcp_server, "load_config", side_effect=AssertionError):
        result = await call(monkeypatch, [text()], NEW)
    assert len(result.content) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("base_url,noted", [(OLD, True), (NEW, False)])
async def test_local_server_follows_the_saved_login(monkeypatch, isolated_config_path, base_url, noted):
    save_config(Config(base_url=base_url, token="t", token_label="l"))
    result = await call(monkeypatch, [text()])
    assert len(result.content) == (2 if noted else 1)
    if noted:
        assert "`actorio login`" in result.content[1].text


@pytest.mark.asyncio
async def test_no_note_without_a_login(monkeypatch, isolated_config_path):
    assert len((await call(monkeypatch, [text()])).content) == 1
