# Zmeelov GPT Action — setup

## What this Action does

The Action sends a structured Yandex SERP observation to the dedicated Neon Function in Frankfurt. The receiver writes only to:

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
4. Paste the complete contents of `openapi.yaml` into the schema editor.
5. Set Authentication to **API Key** → **Bearer**.
6. Enter the exact `ZMELOV_RECEIVER_TOKEN` value created for the Neon Function. Keep it only in the Neon Function secret store and the GPT Action's encrypted Authentication settings; do not put it in repository files, GPT instructions, or public documents.
7. Save and test `checkZmeelovReceiver`. It should return `ok: true`.

The Action schema intentionally contains no credential. The bearer token is supplied through the GPT editor's encrypted Action authentication settings.

## Suggested GPT instructions

Use the following operating rules in the GPT's Instructions field:

- For a requested Zmeelov Yandex snapshot, identify the exact registered business/query/location if the user supplied it. Do not silently change the query or region.
- Search the actual Yandex results for that exact query and location using an available source that demonstrably returns Yandex results. Do not substitute Google, Bing, generic web search, SEO estimates, or remembered knowledge and label them as Yandex.
- If an actual Yandex result page cannot be accessed or its source cannot be established, explain that the snapshot cannot be verified and do not call the save action.
- Extract organic results and Yandex Direct ads separately. Preserve observed positions, destination URLs, titles, snippets, advertiser names, ad text, and display URLs. Do not invent missing fields.
- After obtaining the observed results, call `saveYandexSerpSnapshot` once with `search_engine: "yandex"`, the exact query and location, and the organic/ads arrays.
- Report the Action response, counts and snapshot ID. State clearly that GPT-assisted observations are unverified and are not API-confirmed rankings.
- Never claim that a snapshot was saved unless the Action returns success.
- Never call Google Serper collection from this Action. Never modify Yandex Direct campaigns, budgets, bids, ads, account settings, the existing Yandex Cloud function, Yandex Disk, or publishing integrations.

## Important boundary

A GPT Action is called from a GPT conversation. A button inside the Streamlit Zmeelov app cannot directly start a ChatGPT conversation or force a GPT Action to run. This Action provides the secure GPT-to-Zmeelov write path. A separate caller/automation is required if the desired trigger is a button inside Streamlit.

The Action transports observations; it does not itself fetch Yandex SERPs. The GPT needs a search/browser capability that can genuinely access Yandex result pages. General-purpose web search results are not automatically equivalent to Yandex SERP.

## Deployment and secret checks

The receiver endpoint is deployed separately from the existing Yandex Cloud function. Before testing writes, verify that the function has `ZMELOV_RECEIVER_TOKEN` (write-only secret). Neon automatically injects `DATABASE_URL` for this PostgreSQL-enabled branch; it does not need to be added manually. The token entered in the GPT Action's Bearer authentication must match the Neon secret exactly. Never commit it to GitHub or put it in GPT instructions.

## Endpoint

- Health: `GET /health`
- Snapshot import: `POST /v1/snapshots`
- Region: Neon Frankfurt (`eu-central-1`)
