# Gmail delivery for Zmeelov

The scheduler can deliver notification digests through Gmail SMTP over SSL.

## Environment secrets

Set these only in an explicitly approved runtime/test environment:

- `ZMELOV_GMAIL_USER=pashor.mail@gmail.com`
- `ZMELOV_GMAIL_APP_PASSWORD=<Google app password>`

Optional:

- `ZMELOV_EMAIL_TO=pashor.mail@gmail.com` (defaults to this address)
- `ZMELOV_SMTP_HOST=smtp.gmail.com`
- `ZMELOV_SMTP_PORT=465`

The sender and recipient may be the same mailbox. Remove spaces from the Google app password when storing it; the module also strips spaces.

## Delivery behavior

- Gmail is attempted first when sender and app password are configured.
- Existing Telegram delivery remains the fallback only when Gmail is not configured.
- If Gmail is configured but sending fails, the scheduler records the Gmail error and does not send the same events through Telegram.
- Notification rows are marked sent only after SMTP accepts the message.
- The module uses the existing `zmeelov_serp_notifications` table; no migration is required.

## Safety

No credentials are included in source code. Do not commit the app password. This change only adds source code to the development branch; it does not deploy or alter the working cloud function, its environment, Neon data, or its schedule.
