# Messaging bridges (Telegram / WhatsApp)

Optional text-only bridge between a linked phone account and the workspace AI. The module is disabled unless `MESSAGING_ENABLED=true` and a dedicated worker is running.

## Architecture

```
Telegram / Meta webhook
        |
        v
API router  -- raw body signature / secret + bounded parse
        |
        v
Durable PostgreSQL inbox (per-event outcome, dedupe)
        |
        v
messaging_jobs: pending -> generating -> ready_to_send -> sending -> accepted
                                   \-> failed / cancelled / uncertain
        |
        +--> AI run (existing gateway, local/trusted endpoint) --+
        |                                                       |
        +--> provider delivery (short DB tx, no lock during I/O)-+
```

- The API acknowledges only after accepted events are committed. A database outage returns 5xx so providers retry.
- Per-event savepoints mean one throttled/malformed event cannot roll back valid siblings.
- The worker uses `FOR UPDATE SKIP LOCKED`, claim tokens, leases and short transactions. A job that may already have reached a provider becomes `uncertain` after a crash/timeout and is **never** automatically resent.
- `accepted` means the provider accepted the message. It does not prove device delivery or read. WhatsApp status receipts are stored when Meta sends authenticated status webhooks.

## Configuration

Required for production:

- `MESSAGING_ENABLED=true`
- `MESSAGING_CREDENTIAL_KEY` (>= 32 random characters, dedicated, not `JWT_SECRET`)
- A running messaging worker and `AI_ENABLED=true` with `AI_COMPATIBLE_BASE_URL` pointing to a trusted inference endpoint reachable from the worker container (use a container hostname, not `127.0.0.1`).

Provider credentials can be supplied either by an administrator through **Integrations → Messaging bridges** (encrypted installations) or, for existing deployments, through the legacy environment singleton. Explicit installations are preferred.

Never commit real tokens. All credential fields are write-only and encrypted at rest.

## Local development

```sh
# Telegram is easiest locally: create a bot with @BotFather.
# Expose the API over HTTPS, e.g. cloudflared or ngrok:
cloudflared tunnel --url http://127.0.0.1:8000

# backend/.env
MESSAGING_ENABLED=true
MESSAGING_CREDENTIAL_KEY=<long random value>
AI_ENABLED=true
AI_COMPATIBLE_BASE_URL=http://127.0.0.1:11434/v1

make dev DEV_MESSAGING_WORKER=1
# or in a separate terminal:
make messaging-worker
```

Register the Telegram webhook with the secret header:

```sh
curl -fsS "https://api.telegram.org/bot$TELEGRAM_TOKEN/setWebhook" \
  -H 'Content-Type: application/json' \
  -d '{"url":"https://<tunnel-host>/api/v1/messaging/webhooks/telegram","secret_token":"<webhook-secret>","allowed_updates":["message"]}'

curl -fsS "https://api.telegram.org/bot$TELEGRAM_TOKEN/getWebhookInfo"
# Remove it when done:
curl -fsS "https://api.telegram.org/bot$TELEGRAM_TOKEN/deleteWebhook"
```

WhatsApp:

1. Create a Meta app and WhatsApp Cloud API business phone number.
2. Configure the webhook URL `https://<host>/api/v1/messaging/webhooks/whatsapp` (or the installation-specific URL shown in the UI).
3. Set the verify token, subscribe to `messages`, and keep the app secret for `X-Hub-Signature-256` verification.
4. Choose a Graph API version your Meta app supports; the value is validated at startup/config load. See <https://developers.facebook.com/docs/whatsapp/cloud-api/webhooks/payload-examples>.
5. Free-form replies only work inside the customer service window (24 hours from the latest legitimate inbound message). Outside that window, use approved templates or ask the user to message first. Do not automate personal WhatsApp accounts.

## Operations

- Health: `GET /api/v1/messaging/health` (authenticated) and `/health/ready` (`checks.messaging` is informational/degraded).
- Worker heartbeat: Redis key `ga:messaging:worker:health:<hostname>` with a 60s TTL.
- Metrics: `messaging_events_total`, `messaging_queue_claims_total`, `messaging_inference_latency_ms`, `messaging_delivery_latency_ms`, `messaging_failures_total`, `messaging_uncertain_total`, `messaging_cleanup_total`, `messaging_worker_heartbeat_total`. No user, phone or message labels.
- Queue: `messaging_jobs.status`, `attempt_count`, `next_attempt_at`, `lease_expires_at`.
- Uncertain send: inspect the job and provider dashboard before any manual resend. Resending is an explicit new user action with a new idempotency key.
- Throttling: 429 errors are retried with `Retry-After` and bounded exponential backoff. Never bypass provider limits.
- Worker outage: jobs stay durable in PostgreSQL; start the worker again. In-flight `sending` jobs become `uncertain` after their lease expires.
- Credential rotation/revocation: rotates the installation generation, invalidates pending pairs, and prevents new sends from old links. Previously authorized in-flight calls may still complete.
- Retention: content cleanup defaults to 30 days (`MESSAGING_CONTENT_RETENTION_DAYS`); dedupe inbox defaults to 7 days (`MESSAGING_DEDUPE_RETENTION_DAYS`). Audit events carry identifiers, not message bodies or secrets.
- Logs: never include bot tokens, access tokens, verify tokens, phone numbers or message text. Telegram request URLs contain the bot token, so HTTP client logging is disabled in the worker.

## Security limits and non-goals

- Telegram private-chat sender validation and WhatsApp signature/phone-id checks are required positive controls; do not disable them.
- Pairing is possession plus browser confirmation. A forwarded token cannot activate a link without the authenticated owner confirming the masked remote identity.
- No exactly-once guarantee across external providers. The module guarantees at-most-one automatic send attempt after ambiguity.
- No arbitrary tool/MCP/workflow execution from phone text. The default path is text-only AI generation plus the small `/help`, `/status` and `/ask` commands.
- Local-only processing policy blocks external messaging delivery. Provider terms and template approval requirements still apply.
