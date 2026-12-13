# Metricool integration for AI MEDIA PRO

Status: architecture decision / implementation specification (docs-only).
Branch: `feature/metricool-free-mcp-integration`.

## Decision

Metricool is an optional publishing provider for AI MEDIA PRO, not the publishing engine and not a replacement for the project's own Social Connector.

- Primary initial use: Google Business Profile publishing for the `Армавиртелеремонт` brand.
- Initial account mode: Metricool Free, one brand, up to 20 scheduled/published posts per month.
- Keep the user's approval step inside AI MEDIA PRO before any post is sent or scheduled.
- Do not enable automatic publishing by default. Require a per-post explicit confirmation.
- Keep Metricool optional: the internal publishing queue and other platform adapters must continue to work if Metricool is disconnected.

## Important plan and API distinction

Metricool currently documents two different integration surfaces:

1. **Metricool MCP** — available on Free and paid plans. This is the preferred route for a no-subscription proof of concept, subject to the Free plan's own limits.
2. **Metricool HTTP API** — available only on Advanced and Custom plans. Do not build an HTTP API adapter that assumes Free-plan access. Do not request an upgrade, create paid usage, or store an API token unless the project owner explicitly approves the cost.

Official references:
- Plans and API access: https://help.metricool.com/plans-add-ons-and-api-access-explained-xux1u
- Basic API integration guide: https://help.metricool.com/basic-guide-for-api-integration-r97af
- MCP vs API: https://help.metricool.com/mcp-vs-api-access-what-is-the-difference-5y3ib
- MCP limits: https://help.metricool.com/mcp-limits-and-plan-requirements-h72jg

## Proposed architecture

```
AI MEDIA PRO — Publishing
  ├─ Internal draft editor and approval gate
  ├─ Internal publishing queue / delivery log
  ├─ Native platform adapters (where officially supported)
  └─ Optional Metricool MCP adapter
       ├─ connect using Metricool's supported MCP authentication
       ├─ read connected brand/account metadata
       ├─ prepare and schedule a post only after user approval
       └─ return provider status and planner reference to the delivery log
```

The Metricool MCP connection must be isolated behind a provider interface. Do not couple the Streamlit UI directly to Metricool calls. The MCP adapter must use the existing publishing queue and must not create duplicate deliveries when a native platform adapter already owns that destination.

## Safety and implementation requirements

- Never commit Metricool tokens, OAuth credentials, or account identifiers that function as secrets.
- Store credentials only in the approved runtime secret store; never in source code, SQLite records, logs, or UI output.
- Keep all external publishing disabled until a specific post is approved by the user.
- Make retries idempotent and record provider post IDs/statuses to prevent duplicate posts.
- Do not silently fall back from MCP to the paid HTTP API.
- If MCP access or an action is unavailable on the user's plan, show a clear message and retain the draft in the internal queue.
- No changes to `smm_planner_pro_vmf.py`, `media_library.py`, Video Studio, Video Engine Lite, existing integrations, or `main` are part of this decision.

## Current implementation state

This document records the integration choice and constraints only. It does **not** claim that an MCP client, OAuth flow, publishing adapter, or end-to-end publishing test has been implemented. Those require a separate implementation and test change in an isolated branch before merge/deployment.
