# Zmeelov GPT Action — setup

## What this Action does

The Action sends a structured search-results observation from any supported source to the dedicated Neon Function in Frankfurt. The receiver writes only to:

- `zmeelov_serp_snapshots`
- `zmeelov_serp_snapshot_results`
- `zmeelov_serp_run_journal`

Every Action import is stored as:

- provider: `chatgpt_assisted`
- reliability: `unverified_assistant_observation`
- status: `partial`

It is not a provider-measured ranking and must not be mixed with Serper Google measurements or owned-site verified positions.

## Configure the Action in a custom GPT

1. Open the GPT editor and create or edit the Zmeelov assistant.
2. Enable the web/search capability if it is available in that GPT.
3. In **Actions**, choose **Create new action**.
4. Paste the complete contents of `openapi.yaml` into the schema editor. **This schema is a copy inside GPT Builder, not a live link to GitHub.** Whenever this repository's `openapi.yaml` changes, paste the latest complete file into the GPT Action schema editor again and save the GPT.
5. Set Authentication to **API Key** → **Bearer**.
6. Enter the exact `ZMELOV_RECEIVER_TOKEN` value created for the Neon Function. Keep it only in the Neon Function secret store and the GPT Action's encrypted Authentication settings; do not put it in repository files, GPT instructions, or public documents.
7. Save and test `checkZmeelovReceiver`. It must return both `ok: true` and `database: "ok"`; an HTTP response from the function alone is not enough.
8. Then use the GPT to collect one real, observed search snapshot and explicitly ask it to save the snapshot to Zmeelov. Confirm that the Action `saveSerpSnapshot` returns HTTP 201, a `snapshot_id`, and `stored_in: "neon"`. A health check does not create a snapshot.

The Action schema intentionally contains no credential. The bearer token is supplied through the GPT editor's encrypted Action authentication settings.

## Suggested GPT instructions

Use the following operating rules in the GPT's Instructions field:

- For a requested Zmeelov snapshot, identify the exact registered business/query/location if the user supplied it. Do not silently change the query or region.
- Identify the actual source and search engine. If the requested source is Yandex, use a source that demonstrably returns Yandex results; if Google, use Google results. Never relabel Google/Bing/web results as Yandex, or vice versa.
- If the requested source cannot be accessed or established, explain the limitation and do not claim a verified snapshot.
- Extract organic results and advertising blocks separately when the source exposes them. Preserve observed positions, destination URLs, domains, titles, snippets, advertiser names, ad text, and display URLs. Do not invent missing fields; if a screenshot result has no destination URL, retain its title/domain/snippet and leave the URL empty.
- When the user asks to save or transfer a collected snapshot to Zmeelov, call `saveSerpSnapshot` once after obtaining the observed results. Pass the exact query, region, actual `search_engine`, separate organic/ads arrays, source provenance, and optional original raw snapshot/extraction metadata. Do not stop after displaying JSON or describing the results.
- Report the Action response, counts, snapshot ID and request ID. State clearly that GPT-assisted observations are unverified and are not API-confirmed rankings. If the Action returns an error or no success response, say that the snapshot was not saved.
- Never claim that a snapshot was saved unless the Action returns success.
- Never call Google Serper collection from this Action. Never modify Yandex Direct campaigns, budgets, bids, ads, account settings, the existing Yandex Cloud function, Yandex Disk, or publishing integrations.

## Important boundary

A GPT Action is called from a GPT conversation. A button inside the Streamlit Zmeelov app cannot directly start a ChatGPT conversation or force a GPT Action to run. This Action provides the secure GPT-to-Zmeelov write path. A separate caller/automation is required if the desired trigger is a button inside Streamlit.

The Action transports observations; it does not itself fetch SERPs. The GPT needs a search/browser capability that can genuinely access the requested search results page. General-purpose web search results are not automatically equivalent to a search engine's SERP.

## Deployment and secret checks

The receiver endpoint is deployed separately from the existing Yandex Cloud function. Before testing writes, verify that the function has `ZMELOV_RECEIVER_TOKEN` (write-only secret). Neon automatically injects `DATABASE_URL` for this PostgreSQL-enabled branch; it does not need to be added manually. The token entered in the GPT Action's Bearer authentication must match the Neon secret exactly. Never commit it to GitHub or put it in GPT instructions.

## Endpoint

- Health: `GET /health`
- Snapshot import: `POST /v1/snapshots`
- Region: Neon Frankfurt (`eu-central-1`)

## Troubleshooting zero imported snapshots

- The Streamlit import button is read-only with respect to the GPT Action: it reads rows already stored in Neon and caches them locally.
- A successful `GET /health` confirms receiver and database connectivity, but it does not create a snapshot.
- A new GPT snapshot exists only after the GPT calls `saveSerpSnapshot` and receives HTTP 201 with `stored_in: "neon"` and a `snapshot_id`.
- If the Action returns an error, keep its `request_id`; the Neon Function logs use that ID to identify the failed request. Do not retry repeatedly until the cause is understood.
- If the GPT Action tool is missing, its schema may be stale, or it only returns JSON in chat without calling the Action, no rows will appear in the Streamlit import.
