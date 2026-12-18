# Metricool MCP integration for AI MEDIA PRO

Status: OAuth 2.1 + PKCE hand-off is implemented inside the existing local Streamlit Publisher; account authorization by the user and write/scheduling integration remain pending.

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

- `publishing/metricool_mcp.py`: dependency-free Streamable HTTP MCP transport, dynamic tool discovery, brand-list helper and explicit scheduling-call wrapper using the current `post_schedule_post` tool with legacy aliases.
- `publishing/metricool_oauth.py`: OAuth metadata discovery, dynamic public-client registration, authorization-code + PKCE S256, state validation, token exchange/refresh, and optional Fernet-encrypted local token persistence.
- `publishing/integrated_ui.py`: OAuth connect/disconnect and read-only brand/network diagnostics inside the existing Publisher. Local callback: `http://localhost:8501/?oauth_provider=metricool` (override with `METRICOOL_OAUTH_REDIRECT_URI` if Streamlit uses another port).
- `tests/test_metricool_mcp.py` and `tests/test_metricool_oauth.py`: isolated transport/OAuth tests using mocked HTTP responses.
- `.github/workflows/test-metricool-mcp.yml`: isolated compilation and unit-test workflow.

OAuth tokens are kept in Streamlit session state after login. Persistent storage is enabled only when the user configures a separate `METRICOOL_TOKEN_ENCRYPTION_KEY`; without it, no plaintext token file is written and a restart requires signing in again. The Publisher currently performs read-only brand/network checks; it does not yet schedule or publish posts through Metricool.

## Required next implementation steps

1. Complete the user's browser authorization from the local Publisher and verify the actual connected brand list.
2. Configure `METRICOOL_TOKEN_ENCRYPTION_KEY` in the local Streamlit secrets file if token persistence across restarts is desired; never commit this key.
3. Select the existing `Армавиртелеремонт` brand and verify Google Business Profile (`gmb`) is present in its live connected-network data.
4. Map confirmed user-approved Publisher jobs to Metricool scheduling calls. Preserve platform-specific fields, media constraints, timezone and returned planner URL/status.
5. Make write calls idempotent from the Publisher side and never auto-retry an uncertain schedule request; check Metricool before retrying to avoid duplicate posts.
6. Keep the existing queue authoritative. Mark a job published/scheduled only after Metricool returns a successful provider response.

## Google Business Profile payload rules

Metricool's provider value is `gmb`. Use `gmbData.type = "publication"` for a regular Post: text is required (maximum 1,500 characters) and one image or video may be attached. Use `gmbData.type = "photo"` only for a standalone gallery photo without text. Video without post text is blocked by the Publisher.

The account-level connection key is `gbpData`; do not confuse it with the post provider value `gmb`.

When Metricool returns an explicit provider status of `ERROR`, `FAILED`, or `REJECTED` (for example `INVALID_ARGUMENT`), Publisher records a confirmed failure rather than showing the post as scheduled. Transport timeouts and ambiguous responses remain `unknown` and block automatic retries.

## Read-only analytics inside Publisher

The existing Publisher uses the live MCP tool catalog and exposes the read-only analytics tools when the connected Metricool account provides them:

- `getAnalyticsAvailableMetrics` — list metric definitions for a network; each usable metric is selected by its `fieldId` and shown with its `metricLabel`;
- `getAnalyticsDataByMetrics` — retrieve selected field IDs for a brand and ISO 8601 date-time range;
- `getBestTimeToPostByNetwork` — retrieve posting-time recommendations for supported networks (Facebook, Instagram, LinkedIn, YouTube, TikTok and X/Twitter); it is not available for Google Business Profile or Pinterest;
- `getScheduledPosts` — inspect the remote Metricool calendar for a brand and date range.

The UI discovers exact tool names and builds arguments from each live input schema. The available-metrics call receives the Metricool network identifier (Google Business Profile uses `googleBusinessProfile`, although the Publisher internally calls it `gmb`). The analytics call sends `brandId`, selected `fieldId` values, and timezone-aware `from`/`to` timestamps. Deprecated metrics are excluded from the selector. The calendar check is read-only. The analytics panel does not call scheduling, update, publish, or delete tools. Results are displayed as returned by Metricool; no synthetic values are calculated.

## Preservation boundary

Do not create a separate Streamlit app or parallel Publisher. Preserve `smm_planner_pro_vmf.py`, `media_library.py`, Video Studio, Video Engine Lite, existing integrations, and the current queue/storage contracts. Work only in the agreed integrated-publishing branch until the user separately approves any merge or deployment.
