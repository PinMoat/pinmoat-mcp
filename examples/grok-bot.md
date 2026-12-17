# Connecting pinmoat-mcp to Grok Bot

Grok Bot (the Grok agent that lives on its own cloud computer) supports custom
tooling over MCP — Streamable HTTP for remote servers and stdio commands on the
Bot's computer. See <https://docs.grok.com/grok-bot/mcp> for the current
connector UI and limits.

You need a PinMoat API key first: request a free one at **hello@pinmoat.com**.

## Option A — stdio on the Bot's computer

Use this if the Bot's cloud computer can run Python and reach GitHub/PyPI.

- Command: `pinmoat-mcp`
- Or without installing: `uvx --from git+https://github.com/PinMoat/pinmoat-mcp pinmoat-mcp`
- Environment variable: `PINMOAT_API_TOKEN=<your key>`

## Option B — remote Streamable HTTP (recommended for a cloud agent)

Run the server somewhere reachable from the Bot and point the connector at
`https://<your-host>/mcp`:

```bash
PINMOAT_MCP_TRANSPORT=streamable-http \
PINMOAT_MCP_HOST=0.0.0.0 \
PINMOAT_MCP_PORT=8000 \
PINMOAT_API_TOKEN=<your key> \
pinmoat-mcp
```

The endpoint speaks Streamable HTTP at `/mcp`. The server itself does not
authenticate inbound clients — put it behind your own gateway (Cloudflare
Access, a reverse proxy with a bearer token, a private network) if it is
exposed to the internet.

## Prompts that work well

- "Who are the plumbers competing with Acme Plumbing in Austin, TX? Show the
  three closest that have a website."
- "Find dental offices in Tampa, FL and rank them by distance from the city
  center."
- "I have coordinates 30.2672, -97.7431 — list nearby HVAC contractors within
  5 km."
- "Search for 'starbuks' near Austin, TX and tell me the exact name and
  address in the database."
