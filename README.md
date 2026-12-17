# pinmoat-mcp

**Local competitor lookup for AI agents.** An open-source [MCP](https://modelcontextprotocol.io) server on top of the [PinMoat Places API](https://api.pinmoat.com/docs): 24.5 million US places from Foursquare Open Source Places, answered in one tool call instead of ten web searches.

[![tests](https://github.com/PinMoat/pinmoat-mcp/actions/workflows/tests.yml/badge.svg)](https://github.com/PinMoat/pinmoat-mcp/actions/workflows/tests.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

Works with any MCP client — **Grok Bot**, Claude, Cursor, or your own agent — over stdio or Streamable HTTP.

---

## Why

Ask an agent "who are the plumbers competing with Acme Plumbing in Austin, TX?" and it usually burns 5–10 web searches, reads a few listicles, and still guesses. With this server it is one call:

```json
{
  "tool": "find_competitors",
  "arguments": { "business_name": "Acme Plumbing", "city": "Austin", "state": "TX" }
}
```

The server locates the business in PinMoat's database (typo-tolerant name match, optional city/state), reads its coordinates and category, and returns businesses in the same category within `radius_m` metres, closest first:

```json
{
  "target": {
    "fsq_place_id": "…",
    "name": "Acme Plumbing",
    "address": "100 Congress Ave, Austin, TX 78701",
    "category": "Plumber",
    "website": "https://acmeplumbing.example",
    "tel": "+1 512-555-0101",
    "latitude": 30.2672,
    "longitude": -97.7431
  },
  "competitors": [
    {
      "fsq_place_id": "…",
      "name": "Bob's Plumbing",
      "address": "200 Lavaca St, Austin, TX 78701",
      "category": "Plumber",
      "distance_km": 0.506
    },
    {
      "fsq_place_id": "…",
      "name": "John's Plumbing & Drain",
      "address": "300 South Lamar Blvd, Austin, TX 78704",
      "category": "Plumber",
      "distance_km": 2.508
    }
  ],
  "search": { "category": "63be6904847c3692a84b9b5f", "radius_m": 3000, "returned": 2 },
  "attribution": "Contains data from Foursquare Open Source Places (Apache 2.0)"
}
```

Example output, abridged. Closed and flagged places are filtered out by the API; each query takes ~20–100 ms.

## Tools

| Tool | When the agent uses it | What it returns |
|---|---|---|
| `find_competitors` | The user names a business: *"competitors of Acme Plumbing in Austin"* | Target card + same-category businesses around it, closest first |
| `find_competitors_in_city` | The user asks about a category in a city: *"top plumbers in Tampa, FL"* | Businesses around the city's approximate center (median of matching businesses) |
| `nearby_competitors` | You already have coordinates | Businesses of a category around `lat`/`lon` |
| `search_businesses` | Resolve a name to coordinates, or check spelling | Typo-tolerant matches with address, coordinates, category |
| `list_categories` | Pick a valid `category` alias | 22 niche aliases (`plumbing`, `dental`, `medspa`, `roofing`, …) + top-level categories |

All tools accept `radius_m` (metres, max 25 000) and `limit` (max 20) and return compact JSON with `distance_km`, website and phone when available. Common trade words (`plumber`, `dentist`, `roofer`, `med spa`, `lawyer`, …) are resolved to niche aliases automatically.

## Quickstart

### 1. Get an API key

The server calls the public PinMoat Places API at `https://api.pinmoat.com`. Request a free API key at **hello@pinmoat.com** (mention `pinmoat-mcp`).

### 2. Install

Requires Python 3.11+.

```bash
pip install "git+https://github.com/PinMoat/pinmoat-mcp"
# or run without installing (uv):
uvx --from git+https://github.com/PinMoat/pinmoat-mcp pinmoat-mcp
```

### 3. Connect your MCP client

```json
{
  "mcpServers": {
    "pinmoat": {
      "command": "pinmoat-mcp",
      "env": {
        "PINMOAT_API_TOKEN": "your-api-key"
      }
    }
  }
}
```

- **Grok Bot** — custom tooling over MCP is supported; see [examples/grok-bot.md](examples/grok-bot.md) for stdio and remote Streamable HTTP setups.
- **Claude Desktop / Cursor / other MCP clients** — same `mcpServers` block in their MCP config; `examples/mcp-config.json` is a copy-paste template.

### 4. Ask

> "Who are the plumbers competing with Acme Plumbing in Austin, TX? Show the three closest that have a website."

## How it works

```
Your agent (Grok Bot / Claude / Cursor / …)
        │  MCP — stdio or Streamable HTTP
        ▼
pinmoat-mcp
  find_competitors ──► GET /api/v1/places/suggest   → target coordinates + category
                   └─► GET /api/v1/places/nearby    → same-category competitors
        │  Authorization: Bearer PINMOAT_API_TOKEN
        ▼
api.pinmoat.com — 24.5M US places (Foursquare Open Source Places, dt=2026-11-17)
```

- `find_competitors` validates the name returned by `suggest` against the requested business name, so a missing business fails with a clear message instead of silently returning an unrelated place (the API's autocomplete pads short results with loose matches).
- Unless you pass `category` explicitly, the target's own primary category is used for the `nearby` call.
- There is no separate address geocoder: coordinates come from the business record. For arbitrary addresses, pass `lat`/`lon` to `nearby_competitors` (the agent can geocode them itself) or use `find_competitors_in_city`.
- `find_competitors_in_city` uses the median position of matching businesses in the city as an approximate center — the API does not expose city coordinates yet.

## Self-hosting over Streamable HTTP

For cloud agents (Grok Bot, remote Claude/ChatGPT connectors) run the server as a remote MCP endpoint:

```bash
PINMOAT_MCP_TRANSPORT=streamable-http \
PINMOAT_MCP_HOST=0.0.0.0 \
PINMOAT_MCP_PORT=8000 \
PINMOAT_API_TOKEN=your-api-key \
pinmoat-mcp
# MCP endpoint: http://<host>:8000/mcp
```

The server does not authenticate inbound MCP clients itself — put it behind your own gateway (Cloudflare Access, a reverse proxy, a private network) when exposing it publicly.

### Environment variables

| Variable | Default | Purpose |
|---|---|---|
| `PINMOAT_API_TOKEN` | — | Bearer token for `api.pinmoat.com` (required against the hosted API) |
| `PINMOAT_API_BASE` | `https://api.pinmoat.com` | API base URL (local or self-hosted PinMoat Places API) |
| `PINMOAT_TIMEOUT` | `15` | HTTP timeout, seconds |
| `PINMOAT_MCP_TRANSPORT` | `stdio` | `stdio` or `streamable-http` |
| `PINMOAT_MCP_HOST` | `127.0.0.1` | Streamable HTTP bind host |
| `PINMOAT_MCP_PORT` | `8000` | Streamable HTTP bind port |

## Development

```bash
python3.12 -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/pytest
```

The test suite (30 tests) is hermetic: it runs against an in-process fake of the PinMoat Places API built on `httpx.MockTransport` — no network, no API key. It covers the client error mapping, category/state resolution, name matching, all five tools and the MCP server surface.

## Limitations

- **US only** — the PinMoat Places API serves the US cut of Foursquare OS Places.
- **No address geocoding** — target coordinates come from the business record; pass `lat`/`lon` for arbitrary points.
- **Approximate city center** in `find_competitors_in_city`.
- **Rate limit** — the hosted API allows 60 requests/minute per token.

## Data & license

- Code: [MIT](LICENSE).
- Data: **Contains data from Foursquare Open Source Places (Apache 2.0)** — the attribution is included in every tool response.
- Not affiliated with Foursquare or xAI.

Built by [PinMoat](https://pinmoat.com) — AI Search & Maps visibility for local businesses.
