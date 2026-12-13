# Metricool MCP integration for AI MEDIA PRO

Status: isolated integration foundation, not yet enabled in the main UI.
Branch: `feature/metricool-free-mcp-integration`.

## Decision

Metricool is an optional publishing provider, not a replacement for the internal Publishing queue or native Social Connector.

- Initial brand: `Армавиртелеремонт`.
- Start on Metricool Free; its documented scheduling allowance is 20 posts per month.
- AI MEDIA PRO must show the exact post and require per-post user confirmation before any external write.
- No automatic publishing by default, no paid API fallback, and no paid-plan upgrade without separate approval.
- A disconnected Metricool account must not affect other publishing adapters.

## Official connection

- Remote MCP endpoint: `https://ai.metricool.com/mcp`.
- Authentication: Metricool OAuth through a compatible MCP host.
- Metricool MCP is available on Free and paid plans; Free-plan limits still apply.
- The separate Metricool HTTP API is available only on Advanced and Custom plans.

Official references:
- [Connect Metricool MCP](https://help.metricool.com/how-to-connect-metricools-mcp-eqp9h)
- [MCP limits and plan requirements](https://help.metricool.com/mcp-limits-and-plan-requirements-h72jg)
- [Metricool MCP FAQ](https://help.metricool.com/faqs-about-the-metricool-mcp-1i3w0)
- [MCP vs API](https://help.metricool.com/mcp-vs-api-access-what-is-the-difference-5y3ib)

## Important Google Business Profile limitation

Metricool's current MCP FAQ lists Instagram, TikTok, LinkedIn, Facebook, X, YouTube, Pinterest, Threads, Bluesky and Twitch, but does not list Google Business Profile as an MCP publishing network. Metricool's normal product does document Google Business Profile scheduling, but that does not prove that the remote MCP exposes it.

Therefore:
- Do not route `google_business_profile` jobs to Metricool MCP until the connected server's discovered tools/schema and a controlled test explicitly confirm GBP support.
- Keep Google Business Profile jobs in the internal queue or use a separately verified official adapter.
- Do not silently substitute another network or mark a queued post as published without provider confirmation.

## Code added

- `publishing/metricool_mcp.py`: dependency-free Streamable HTTP MCP transport, dynamic tool discovery, brand-list helper and explicit scheduling call wrapper.
- `tests/test_metricool_mcp.py`: isolated transport tests using mocked HTTP responses.

The client:
- Uses HTTPS only.
- Requires a short-lived OAuth bearer token supplied by the hosting MCP client/runtime secret store.
- Does not implement OAuth login, persist tokens, print credentials, or log response bodies.
- Does not retry write calls; a second schedule call could create a duplicate.
- Discovers tools before calling them and does not assume Google Business Profile is supported.

## Current limitation / next integration step

The new client is an isolated transport foundation. The AI MEDIA PRO Streamlit app is not yet an OAuth-capable remote MCP host, and Metricool's supported OAuth clients do not provide a generic token export workflow in the current setup guide. Do not paste a Metricool password, API key, or long-lived token into source code.

Next step is to connect through a supported OAuth-capable host and establish a secure token hand-off (or implement a reviewed OAuth callback flow) before wiring the client into the Streamlit publishing UI. Until then, the internal queue remains authoritative and no Metricool call is made from the app.

## Preservation boundary

No edits to `smm_planner_pro_vmf.py`, `media_library.py`, Video Studio, Video Engine Lite, existing integrations, or `main` are part of this change.
