# Publishing storage: Yandex Disk Bridge

The Publishing storage adapter is implemented in the existing
`publishing/media_store.py` on the canonical branch
`feature/ai-media-pro-integrated-publishing`.

It uses the already deployed Yandex Disk Bridge. It does not create another
Bridge service, change the deployed Yandex Cloud Function, or require another
Streamlit application.

## Before configuring Streamlit Secrets

Configure the Secrets only in the Streamlit deployment that is confirmed to
run this branch with `smm_planner_pro_vmf.py` as its main file. Secrets added
to a different deployment will not affect this branch.

Do not create a second Streamlit app for this setup. If the currently deployed
app is running another branch or entrypoint, changing its Secrets alone will
not add the Publishing adapter; first verify its Repository, Branch and Main
file path.

## Providers

- `local` (default): preserves the existing local private-file storage behavior.
- `yandex_disk`: stores Publishing media through the existing Yandex Disk Bridge.

## Streamlit Secrets

After confirming the deployment source, add these values to that app's Secrets:

```toml
PUBLISHING_STORAGE_PROVIDER = "yandex_disk"
PUBLISHING_YANDEX_BRIDGE_API_KEY = "the existing BRIDGE_API_KEY value"
```

The endpoint is already set to the current Yandex Cloud Function URL. If the
function URL changes, optionally set:

```toml
PUBLISHING_YANDEX_BRIDGE_URL = "https://functions.yandexcloud.net/d4e2o08spvmfn60pl3dg"
```

Never place the API key in Git, source code, screenshots, logs, or chat
messages. The key must match the `BRIDGE_API_KEY` configured in the Yandex
Cloud Function.

## Upload and retrieval

- The adapter requests `action=upload_link` from the Bridge.
- It uploads the bytes directly to the returned temporary URL with HTTP `PUT`.
- The `X-API-Key` header is sent only to the Bridge endpoint, never to the
  signed Yandex Disk URL.
- Files are stored in the Bridge's configured `Скрины` folder with
  deterministic SHA-256 filenames prefixed by `publishing_`.
- On duplicate upload, the adapter verifies the existing remote file checksum
  before reusing it.
- For downloads, the adapter supports the Bridge's inline Base64 response and
  its temporary `download_url` response for larger files.
- Remote files are downloaded to a temporary local path only while the
  Telegram worker is processing the job; the temporary copy is removed
  afterwards.

## Publishing database: Neon PostgreSQL

The Publishing database can use Neon PostgreSQL through the existing
`DATABASE_URL` secret. The existing SQLite database remains the fallback when
that secret is absent.

Add the complete pooled PostgreSQL connection string from Neon to the Secrets
of the same Streamlit deployment that runs this code:

```toml
DATABASE_URL = "postgresql://user:password@host/database?sslmode=require"
```

Do not paste the connection string into GitHub, source code, screenshots, or
chat. The application reads it directly from Streamlit Secrets; the value is
never displayed in the UI.

When `DATABASE_URL` is present:

- Publishing tests the connection with `SELECT 1`.
- The existing Publishing tables are initialized in Neon.
- On first initialization, existing rows from `data/publishing.sqlite3` are
  copied to Neon in dependency order. The SQLite source file is not deleted or
  modified.
- A migration marker in Neon prevents the same initial copy from running
  again. Inserts are conflict-safe.
- The planner calendar reads scheduled Publishing jobs from the same
  configured database.
- If Neon cannot be reached, Publishing shows a connection error and does not
  silently write new records to SQLite.

If `DATABASE_URL` is absent, Publishing continues using its existing SQLite
database. The PostgreSQL driver is installed from `requirements.txt`.

The Neon check and migration run only when the deployed application actually
uses this code. Adding a Secret to a different Streamlit deployment or to an
app running another branch will not activate this integration.

## Current Bridge limitations

The deployed Bridge contract used here supports `list`, `get`,
`upload_link`, and `upload`. It does not expose delete, move, copy, folder
creation, or trash-management actions. Therefore this adapter does not
automatically delete remote files or empty the Yandex Disk trash. No
destructive cleanup is enabled.

## Safe verification

1. Confirm that the existing Streamlit app runs
   `feature/ai-media-pro-integrated-publishing` with
   `smm_planner_pro_vmf.py` as its main file.
2. Add the two required Secrets to that existing app only.
3. Open Publishing and click **Проверить Yandex Disk Bridge**. This performs
   a read-only `list` request.
4. Upload a small test image first. Confirm the saved job shows media attached.
5. Check the `Скрины` folder in Yandex Disk for a
   `publishing_<sha256>.<ext>` file.
6. Only after the small-file test, test a larger non-confidential file.
7. Do not enable the Telegram worker or real social publishing as part of this
   storage test.

The current Streamlit uploader UI has a 200 MB per-file cap; the Bridge itself
accepts up to 500 MB. Raising the UI cap is a separate change and is not
included in this adapter.

The local provider remains the default unless
`PUBLISHING_STORAGE_PROVIDER = "yandex_disk"` is explicitly configured.
