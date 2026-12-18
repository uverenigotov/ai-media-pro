# Publishing storage — Yandex Disk Bridge

The Publishing storage adapter is part of the existing AI MEDIA PRO Publisher. It does not create another Bridge service, Streamlit application, or storage database.

## Providers

- `local` (default): existing private local-file storage.
- `yandex_disk`: existing Yandex Disk Bridge in the private `Скрины` folder.

## Streamlit Secrets

The existing deployment must run branch `feature/ai-media-pro-integrated-publishing` with `smm_planner_pro_vmf.py` as its main file.

Required existing settings:

```toml
PUBLISHING_STORAGE_PROVIDER = "yandex_disk"
PUBLISHING_YANDEX_BRIDGE_API_KEY = "the existing BRIDGE_API_KEY value"
```

The current Bridge endpoint is already the default:

```text
https://functions.yandexcloud.net/d4e2o08spvmfn60pl3dg
```

Only set `PUBLISHING_YANDEX_BRIDGE_URL` if the deployed function URL changes. Never paste secrets into GitHub, screenshots, logs, or chat. Do not change Secrets as part of a code-only audit.

## Bridge contract

The deployed Cloud Function supports four actions:

- `list` — enumerate files and folders.
- `get` — return small files as Base64 and large files through a temporary URL.
- `download_link` — return a temporary HTTPS download URL for any supported file size.
- `upload_link` — return a short-lived signed URL for direct HTTP PUT.

The Bridge itself stores `YANDEX_DISK_TOKEN` and `BRIDGE_API_KEY) as Yandex Cloud environment variables. The Publisher sends `X-API-Key) only to the Bridge; the key is never forwarded to signed Yandex URLs.

## Non-destructive diagnostics

The Publisher connection check performs:

1. a `list` request;
2. a `download_link` request for one existing supported media file, if available;
3. an `upload_link` request for a unique temporary name.

The test does not send file bytes with PUT and therefore does not create a test file. The UI explicitly distinguishes successful link preflight from an actual upload.

Actual media upload uses the returned PUT URL, then verifies the remote file's size and MIME type. Duplicate SHA-256 paths are reused only after downloading and checking the full checksum. Temporary local downloads are removed after the operation.

## Metricool media handoff

For Google Business Profile media, the Publisher obtains a short-lived HTTPS Yandex URL immediately before calling Metricool. It does not store or display the signed URL. Local uploads are mirrored to the private Yandex folder first. Existing remote Yandex media is not uploaded a second time.

Metricool scheduling is a separate external action and still requires the user's explicit confirmation. A storage check never creates or schedules a social post.

## Neon PostgreSQL

The existing Neon connection is separate from file storage. Publisher's `SELECT 1` check verifies database connectivity; it does not prove that Yandex Disk or Metricool media delivery works.

The database stores publication records and media metadata. It does not store signed Yandex URLs or file bytes. Keep the existing Neon setup and migration markers; do not recreate tables or migrate data during a storage check.

## Bridge source maintenance

The source file is `cloud_functions/yandex_disk_bridge/index.py`. It now includes `list`, `get`, `download_link`, and `upload_link), matching the deployed user's supplied function contract. Updating the GitHub source does not deploy the Cloud Function. Do not redeploy or modify Yandex Cloud environment variables without explicit approval.

The Bridge has no delete/move/copy action. No automatic remote cleanup is enabled.

## Test commands

```powershell
.\.venv\Scripts\python.exe -m unittest tests.test_publishing_storage_adapter tests.test_metricool_media tests.test_yandex_disk_bridge tests.test_yandex_disk_upload tests.test_yandex_disk_cloud_function -v
```

These are offline contract tests with mocked HTTP responses. They do not prove live account credentials, network availability, or an actual Metricool publication.
