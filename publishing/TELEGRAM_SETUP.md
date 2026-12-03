# Telegram Bot API adapter

## Current state

The adapter in `publishing/telegram.py` supports:
- text posts via `sendMessage`;
- image uploads via `sendPhoto`;
- video uploads via `sendVideo`;
- returning Telegram's `message_id` for delivery tracking.

It is intentionally **not connected to the queue worker or the Streamlit UI**. Calling
`publish_telegram(...)` performs a real send. The CLI remains dry-run-only, so scheduled
jobs cannot publish accidentally.

## Requirements

1. Create/use the existing Telegram bot.
2. Add it as an administrator to the target channel and grant permission to post messages.
3. Obtain the target channel ID (a public channel username such as `@channel_name`
   may be used where Telegram permits it).
4. Store credentials in the runtime's secret manager/environment, never in source code,
   SQLite, screenshots, or chat messages:
   - `PUBLISHING_TELEGRAM_BOT_TOKEN`
   - `PUBLISHING_TELEGRAM_CHAT_ID`
5. Set `PUBLISHING_DB_PATH` to the publication module's SQLite database and pass the
   matching `PUBLISHING_MEDIA_DIR` as `media_root`.

## Safety and limitations

- No token is committed to this repository.
- The adapter does not poll updates or read private conversations.
- It only posts to the configured chat/channel.
- Image/video files are uploaded from the private media store; they are not made public.
- Telegram Bot API limits and channel permissions apply.
- No live test or real publication was performed as part of development.
- The adapter must be reviewed and explicitly enabled by the project owner before
  connecting it to the worker or enabling scheduled sends.

## Manual smoke-test checklist (not run)

- Confirm bot is an administrator in the intended channel with post permission.
- Confirm the configured chat ID points to the intended destination.
- Use a non-sensitive test message and a manually invoked adapter only after explicit approval.
- Verify the resulting message in the channel and compare returned `message_id`.
