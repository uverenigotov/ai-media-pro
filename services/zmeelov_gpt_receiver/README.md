# Zmeelov GPT receiver

Separate authenticated Neon Function for importing source-attributed SERP observations from GPT, screenshots, and other sources.

- `GET /health`: liveness only; no secrets or database details.
- `POST /v1/snapshots`: authenticated JSON import.
- Required user-defined secret: `ZMELOV_RECEIVER_TOKEN` (Bearer token).
- Neon automatically injects the branch-scoped `DATABASE_URL` because PostgreSQL is enabled on this branch; do not add or copy it manually.
- Writes only to `zmeelov_serp_snapshots`, `zmeelov_serp_snapshot_results`, and `zmeelov_serp_run_journal`.
- Marks every imported result `unverified_assistant_observation`; never mixes it with Serper measured rankings.
- Does not call an LLM, Serper, Yandex Cloud, Yandex Disk, or the publishing subsystem.
- A schedule can only invoke the function; it cannot make ChatGPT generate an answer. GPT snapshot generation needs a separately approved model invocation or a ChatGPT-side caller.

Payload:
```json
{
  "target": {
    "business_slug": "example-business",
    "query": "ремонт телевизоров Армавир",
    "location": "Армавир, Россия",
    "country_code": "RU",
    "search_engine": "google",
    "language": "ru"
  },
  "source": { "name": "Google", "type": "browser_observation", "url": "https://www.google.com/search?q=example" },
  "metadata": { "device": "desktop" },
  "snapshot": {
    "checked_at": "2026-12-23T09:00:00+03:00",
    "organic": [{"position": 1, "url": "https://example.com", "title": "Example", "snippet": ""}],
    "ads": []
  }
}
```

The receiver is a transport/storage endpoint only. It does not scrape Google or Yandex.
