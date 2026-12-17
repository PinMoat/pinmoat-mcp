"""Tests for the MCP server surface: tool registration and call results."""

from __future__ import annotations

import json

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from pinmoat_mcp.server import build_server

EXPECTED_TOOLS = {
    "find_competitors",
    "find_competitors_in_city",
    "nearby_competitors",
    "search_businesses",
    "list_categories",
}


async def test_server_exposes_expected_tools_with_descriptions(client):
    server = build_server(client)
    tools = await server.list_tools()
    assert {tool.name for tool in tools} == EXPECTED_TOOLS
    for tool in tools:
        assert tool.description and len(tool.description) > 40
        assert tool.input_schema["type"] == "object"
    find = next(tool for tool in tools if tool.name == "find_competitors")
    assert find.input_schema["required"] == ["business_name"]
    assert set(find.input_schema["properties"]) == {
        "business_name",
        "city",
        "state",
        "radius_m",
        "category",
        "limit",
    }


async def test_call_tool_returns_structured_json_content(client):
    server = build_server(client)
    result = await server.call_tool(
        "find_competitors",
        {"business_name": "Acme Plumbing", "city": "Austin", "state": "TX"},
    )
    assert result.is_error is False
    payload = json.loads(result.content[0].text)
    assert payload["target"]["name"] == "Acme Plumbing"
    assert [c["name"] for c in payload["competitors"]] == [
        "Bob's Plumbing",
        "John's Plumbing & Drain",
    ]
    assert result.structured_content == payload


async def test_call_tool_domain_error_is_a_tool_error_with_the_message(client):
    server = build_server(client)
    with pytest.raises(ToolError) as excinfo:
        await server.call_tool(
            "nearby_competitors",
            {"lat": 30.2672, "lon": -97.7431, "category": "spaceship"},
        )
    assert "Unknown category" in str(excinfo.value)
    assert "plumbing" in str(excinfo.value)
