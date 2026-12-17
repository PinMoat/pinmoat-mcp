"""MCP server exposing PinMoat Places tools to AI agents.

Run over stdio (default, for local MCP clients such as Grok Bot's computer,
Claude Desktop or Cursor):

    pinmoat-mcp

Or as a remote Streamable HTTP server:

    PINMOAT_MCP_TRANSPORT=streamable-http PINMOAT_MCP_PORT=8000 pinmoat-mcp
"""

from __future__ import annotations

import os
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from . import __version__, service
from .client import PinMoatClient, PinMoatError

INSTRUCTIONS = """\
PinMoat Places gives you search over 24.5 million US businesses (Foursquare Open
Source Places): names, addresses, coordinates, categories, websites and phones.
The main job is finding local competitors.

Typical workflow:
1. find_competitors(business_name, city, state) — the user names a business.
2. find_competitors_in_city(city, state, category) — the user asks about a
   category in a city, e.g. "top plumbers in Tampa, FL".
3. nearby_competitors(lat, lon, category) — you already have coordinates.
4. search_businesses(query) — resolve a name to coordinates, or check spelling.
5. list_categories() — pick a valid category alias (plumbing, dental, medspa...).

Coverage is US-only. Closed and flagged places are already excluded. Distances
in responses are in kilometres; radius_m in requests is in metres.
Data attribution: Contains data from Foursquare Open Source Places (Apache 2.0).
"""


def build_server(client: PinMoatClient | None = None) -> MCPServer:
    """Create the MCPServer instance with all tools registered."""
    api = client or PinMoatClient.from_env()
    mcp = MCPServer(
        name="pinmoat",
        title="PinMoat Places",
        version=__version__,
        website_url="https://pinmoat.com",
        instructions=INSTRUCTIONS,
    )

    @mcp.tool()
    async def find_competitors(
        business_name: str,
        city: str | None = None,
        state: str | None = None,
        radius_m: int = 3000,
        category: str | None = None,
        limit: int = 10,
    ) -> dict[str, Any]:
        """Find local competitors of a specific US business.

        Looks the business up by name (optionally with city and state) in
        PinMoat's database of 24.5M US places, takes its coordinates and
        category, and returns businesses in the same category within radius_m
        metres, closest first. Closed and flagged places are excluded.

        Use this when the user names a business, e.g. "Who are the competitors
        of Acme Plumbing in Austin, TX?" or "Find plumbers near Glow Med Spa".
        If the business is not found, try search_businesses() first, or pass
        explicit coordinates to nearby_competitors().
        """
        try:
            return await service.find_competitors(
                api,
                business_name=business_name,
                city=city,
                state=state,
                radius_m=radius_m,
                category=category,
                limit=limit,
            )
        except PinMoatError as error:
            raise ToolError(str(error)) from error

    @mcp.tool()
    async def find_competitors_in_city(
        city: str,
        category: str,
        state: str | None = None,
        radius_m: int = 8000,
        limit: int = 10,
    ) -> dict[str, Any]:
        """Find businesses of a category in a US city when no specific business is named.

        Example: "Who are the top plumbers in Tampa, Florida?" or "List dental
        offices in Austin, TX". The search center is the median position of
        matching businesses in the city (an approximate city center).
        `category` is a niche alias from list_categories() (plumbing, dental,
        medspa, roofing, ...); common trade words like "plumber" also work.
        """
        try:
            return await service.find_competitors_in_city(
                api,
                city=city,
                state=state,
                category=category,
                radius_m=radius_m,
                limit=limit,
            )
        except PinMoatError as error:
            raise ToolError(str(error)) from error

    @mcp.tool()
    async def nearby_competitors(
        lat: float,
        lon: float,
        category: str | None = None,
        radius_m: int = 3000,
        limit: int = 10,
    ) -> dict[str, Any]:
        """List businesses of a category around explicit coordinates.

        Use when you already know the latitude/longitude (the user gave an
        address you geocoded, or you have a business's coordinates). radius_m
        is in metres (max 25000). Pass a category alias (e.g. "plumbing") to
        get real competitors; without it you get all nearby businesses.
        """
        try:
            return await service.nearby_competitors(
                api,
                lat=lat,
                lon=lon,
                category=category,
                radius_m=radius_m,
                limit=limit,
            )
        except PinMoatError as error:
            raise ToolError(str(error)) from error

    @mcp.tool()
    async def search_businesses(
        query: str,
        city: str | None = None,
        state: str | None = None,
        lat: float | None = None,
        lon: float | None = None,
        category: str | None = None,
        limit: int = 5,
    ) -> dict[str, Any]:
        """Search US businesses by name (typo-tolerant) with optional location bias.

        Returns matching businesses with addresses, coordinates and categories.
        Use it to resolve a business name to coordinates or a fsq_place_id
        before calling nearby_competitors(), or to check how a business is
        spelled in the database. Pass lat and lon together to bias results
        towards a location.
        """
        try:
            return await service.search_businesses(
                api,
                query=query,
                city=city,
                state=state,
                lat=lat,
                lon=lon,
                category=category,
                limit=limit,
            )
        except PinMoatError as error:
            raise ToolError(str(error)) from error

    @mcp.tool()
    async def list_categories(query: str | None = None) -> dict[str, Any]:
        """List category niche aliases accepted by the category argument.

        Returns the niche aliases (plumbing, dental, medspa, roofing, ...) and
        top-level Foursquare categories. Optionally filter by a substring with
        `query`, e.g. "dental".
        """
        try:
            return await service.list_categories(api, query=query)
        except PinMoatError as error:
            raise ToolError(str(error)) from error

    return mcp


def main() -> None:
    """Console-script entry point: stdio by default, Streamable HTTP on request."""
    import logging

    # Keep stderr clean for stdio clients: httpx logs every request at INFO.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)

    transport = os.environ.get("PINMOAT_MCP_TRANSPORT", "stdio").strip().lower()
    server = build_server()
    if transport == "stdio":
        server.run(transport="stdio")
    elif transport in {"http", "streamable-http"}:
        host = os.environ.get("PINMOAT_MCP_HOST", "127.0.0.1")
        try:
            port = int(os.environ.get("PINMOAT_MCP_PORT", "8000"))
        except ValueError:
            raise SystemExit("PINMOAT_MCP_PORT must be an integer") from None
        server.run(transport="streamable-http", host=host, port=port)
    else:
        raise SystemExit(
            f"Unknown PINMOAT_MCP_TRANSPORT={transport!r}: use 'stdio' or 'streamable-http'"
        )
