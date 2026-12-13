# Metricool MCP integration for AI MEDIA PRO

Status: MCP transport foundation is present in the integrated publishing branch; OAuth hand-off and Publisher UI wiring remain in progress.

Working branch: `feature/ai-media-pro-integrated-publishing`.
Remote MCP endpoint: `https://ai.metricool.com/mcp`.

## Architecture decision

Metricool is a provider inside the existing AI MEDIA PRO Publisher. It is not a second application and does not replace the internal publication queue or existing native adapters.

- Initial Metricool brand: `Армавиртелеремонт`.
- Use the existing connected Metricool brand and its already-authorized social accounts.
- The connected Metricool brand currently reports `gbpData` for the Google Business Profile location. Metricool's scheduling tool schema accepts provider `gmb` and `gmbData` post types (`publication` and `photo`). Therefore Google Business Profile is included in the Metricool integration scope; do not treat it as unsupported.
- AI MEDIA PRO must show the exact post and require per-post user confirmation before any external write.
- No automatic publishing by default, no paid API fallback, and no paid-plan upgrade without separate approval.
- A disconnected Metricool account must not affect other publishing adapters.

## Official connection and plan boundaries

Metricool documents URL-based HTTP/OAuth for supported MCP clients and supports MCP on Free and paid plans. The separate Metricool HTTP API is available only on Advanced and Custom plans.

- MCP endpoint: `https://ai.metricool.com/mcp`
- OAuth connection guide: https://help.metricool.com/how-to-connect-metricools-mcp-eqp9h
- MCP limits and plan requirements: https://help.metricool.com/mcp-limits-and-plan-requirements-h72jg
- MCP FAQ: https://help.metricool.com/faqs-about-the-metricool-mcp-1i3w0
- MCP vs API: https://help.metricool.com/mcp-vs-api-access-what-is-the-difference-5y3ib
- Google Business Profile scheduling: https://help.metricool.com/schedule-and-post-on-google-business-profile-rgq1m

Do not request or store the user's Metricool password. Do not put access tokens in source code, logs, or chat messages.

## Current implementation

- `publishing/metricool_mcp.py`: dependency-free Streamable HTTP MCP transport, dynamic tool discovery, brand-list helper and explicit scheduling-call wrapper.
- `tests/test_metricool_mcp.py`: isolated transport tests using mocked HTTP responses.
- `.github/workflows/test-metricool-mcp.yml`: isolated compilation and unit-test workflow.

The client currently accepts an OAuth bearer token supplied by a hosting MCP client/runtime secret store. It does not yet initiate OAuth itself, persist refresh tokens, or connect to the Streamlit Publisher UI.

## Required next implementation steps

1. Implement the Metricool MCP OAuth 2.1 authorization-code + PKCE hand-off using the server's published discovery metadata. Validate issuer, redirect URI, state, PKCE and resource audience. Do not guess authorization/token endpoints.
2. Store tokens encrypted using the existing secure storage pattern and a dedicated Metricool token table/secret; never mix them with VK credentials.
3. Add a Metricool connection/status panel inside `publishing/integrated_ui.py`, not a new app.
4. Read brands and connected networks, select the existing `Армавиртелеремонт` brand, and expose supported networks including Google Business Profile (`gmb`) only when returned by the connected account/tool schema.
5. Map confirmed user-approved Publisher jobs to Metricool scheduling calls. Preserve platform-specific fields, media constraints, timezone and returned planner URL/status.
6. Make write calls idempotent from the Publisher side and never auto-retry an uncertain schedule request; check Metricool before retrying to avoid duplicate posts.
7. Keep the existing queue authoritative. Mark a job published/scheduled only after Metricool returns a successful provider response.

## Google Business Profile payload rules

Metricool's provider value is `gmb`. Use `gmbData.type = "publication"` for a text update (text required, maximum 1,500 characters) or `gmbData.type = "photo"` for a gallery photo (media required; no text of its own). Do not silently convert one type into the other.

The account-level connection key is `gbpData`; do not confuse it with the post provider value `gmb`.

## Preservation boundary

Do not create a separate Streamlit app or parallel Publisher. Preserve `smm_planner_pro_vmf.py`, `media_library.py`, Video Studio, Video Engine Lite, existing integrations, and the current queue/storage contracts. Work only in the agreed integrated-publishing branch until the user separately approves any merge or deployment.
