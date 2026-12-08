# Publishing storage: Yandex Disk Bridge

The Publishing storage adapter is implemented in the existing `publishing/media_store.py`.
It does not add another Bridge service and does not change the deployed Yandex Cloud Function.

## Providers

- `local` (default): preserves the existing local private-file storage behavior.
- `yandex_disk`: stores Publishing media through the existing Yandex Disk Bridge.

## Streamlit Secrets

Add these values to the **isolated Publishing preview app** first:

```toml
PUBLISHING_STORAGE_PROVIDER = "yandex_disk"
PUBLISHING_YANDEX_BRIDGE_API_KEY = "the existing BRIDGE_API_KEY value"
```

The endpoint is already set to the current Yandex Cloud Function URL. If the function URL changes, optionally set:

```toml
PUBLISHING_YANDEX_BRIDGE_URL = "https://functions.yandexcloud.net/d4e2o08spvmfn60pl3dg"
```

Never place the API key in Git, source code, screenshots, logs, or chat messages. The key must match the `BRIDGE_API_KEY` configured in the Yandex Cloud Function.

## Upload and retrieval

- The adapter requests `action=upload_link` from the Bridge.
- It uploads the bytes directly to the returned temporary URL with HTTP `PUT`.
- The `X-API-Key` header is sent only to the Bridge endpoint, never to the signed Yandex Disk URL.
- Files are stored in the Bridge's configured `Скрины` folder with deterministic SHA-256 filenames prefixed by `publishing_`.
- On duplicate upload, the adapter verifies the existing remote file checksum before reusing it.
- For downloads, the adapter supports the Bridge's inline Base64 response and its temporary `download_url` response for larger files.
- Remote files are downloaded to a temporary local path only while the Telegram worker is processing the job; the temporary copy is removed afterwards.

## Data boundary

The current Publishing metadata and queue remain in the isolated SQLite database. This change does not connect Neon or migrate database records. Neon remains a future database-provider step.

## Current Bridge limitations

The deployed Bridge contract used here supports `list`, `get`, `upload_link`, and `upload`. It does not expose delete, move, copy, folder creation, or trash-management actions. Therefore this adapter does not automatically delete remote files or empty the Yandex Disk trash. No destructive cleanup is enabled.

## Safe verification

1. Configure the two required Secrets in the isolated preview app.
2. Keep the provider set to `yandex_disk` only in that preview app.
3. Open Publishing and click **Проверить Yandex Disk Bridge**. This performs a read-only `list` request.
4. Upload a small test image first. Confirm the saved job shows media attached.
5. Check the `Скрины` folder in Yandex Disk for a `publishing_<sha256>.<ext>` file.
6. Only after the small-file test, test a larger non-confidential file. The adapter uses direct signed upload, not the Bridge's 1 MB inline upload action.
7. Do not enable the Telegram worker or real social publishing as part of this storage test.

The current Streamlit uploader UI has a 200 MB per-file cap; the Bridge itself accepts up to 500 MB. Raising the UI cap is a separate Streamlit configuration change and is not included in this adapter commit.

The local provider remains the default unless `PUBLISHING_STORAGE_PROVIDER = "yandex_disk"` is explicitly configured.
