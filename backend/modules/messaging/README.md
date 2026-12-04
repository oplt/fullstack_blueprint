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
- The shared Redis send gate runs on a credential-free claim snapshot **before** the final database fence. Only after the gate admits does the worker revalidate binding, installation generation, owner, policy, WhatsApp window, lease and queue deadline under locks, then commit a durable `send_token` and an immutable delivery context. No database transaction spans provider I/O. A gate denial before I/O is retryable and does not consume a delivery attempt; it is never recorded as uncertain.
- Known provider acceptance is written to PostgreSQL first, with bounded same-token retries if the database is briefly unavailable. Metrics, circuit state and audit are best-effort afterwards; a Redis or telemetry failure can never erase a provider message ID or trigger a second provider call.
- Generation and delivery have separate durable attempt budgets (`generation_attempt_count`, `delivery_attempt_count`), plus a separate `admission_deferrals` counter for pre-I/O gate denials. Claiming selects the counter by stage, so a generation exhausted at its final attempt still leaves the completed reply eligible for its own delivery budget. Every job has an immutable `deadline_at`; claims, retries and sends check it rather than recomputing queue age. A retry that would land beyond the deadline fails terminally. Provider `Retry-After` is a floor and local jitter is capped. A completed AI run is reused after a crash only when owner, origin, prompt-version snapshot and correlation still match; an ambiguous running or missing correlated run fails closed.
- `accepted` means the provider accepted the message. It does not prove device delivery or read. WhatsApp status receipts are committed only after their event timestamp passes bounded retention/skew validation, then correlated in a separate transaction. Invalid evidence is never inserted into the scoped status-uniqueness row, so a later legitimate receipt for the same status is not suppressed. The worker repairs any correlation deferred by a concurrent send or database error.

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
- Worker heartbeat: Redis key `ga:messaging:worker:health:<hostname>:<pid>:<instance>`; TTL is at least 60 seconds and three heartbeat intervals.
- Metrics: `messaging_events_total`, `messaging_queue_claims_total`, `messaging_inference_latency_ms`, `messaging_delivery_latency_ms`, `messaging_failures_total`, `messaging_uncertain_total`, `messaging_cleanup_total`, `messaging_worker_heartbeat_total`. No user, phone or message labels.
- Queue: `messaging_jobs.status`, generation/delivery attempt counters, `next_attempt_at`, `deadline_at`, `lease_expires_at`, `ai_run_id`/`ai_run_phase` and `prompt_version_id`.
- Uncertain send: inspect the job and provider dashboard before any manual resend. Resending is an explicit new user action with a new idempotency key. Manual resend (`MESSAGING_RESEND_ENABLED=false` by default) requires the immutable original binding, installation generation, recipient and current policy/window; it creates a new job with `parent_job_id` and leaves the original untouched. Cancellation (`MESSAGING_CANCEL_ENABLED=false` by default) is limited to pending/generating/ready_to_send work; a `sending` row may already be accepted and is not presented as safely cancellable.
- Throttling: 429 errors are retried with `Retry-After` and bounded exponential backoff. Never bypass provider limits.
- Worker outage: jobs stay durable in PostgreSQL; start the worker again. In-flight `sending` jobs become `uncertain` after their lease expires.
- Credential rotation/revocation: rotates the installation generation, invalidates pending pairs, and prevents new sends from old links. Rotation resets webhook status and clears the previous observation generation. Webhook configure/inspect operations take a short durable operation lease (`operation_status`, generation, started_at), release the database transaction during HTTP, and fence the final update by generation. A rotation or revocation during the remote call marks the operation `needs_reconciliation` instead of pretending the new state is configured. Use `POST /installations/{id}/webhook/reconcile` for a read-only remote probe and `POST /installations/{id}/revocation/finalize` to finish a stuck local revocation when credentials are already gone. The final send fence still happens before the provider call; a rotation that commits after it but during the external request is an unavoidable residual race, so treat those calls as potentially accepted and never auto-resend them.
- Retention: content cleanup defaults to 30 days (`MESSAGING_CONTENT_RETENTION_DAYS`); owner outbound request IDs and noncontent payload hashes are retained for 365 days to prevent retries from targeting a relinked phone. Once the original job is removed, an exact retry returns 409. Dedupe inbox defaults to 7 days (`MESSAGING_DEDUPE_RETENTION_DAYS`) and is never shorter than the accepted event age plus clock skew. Receipt event rows follow dedupe retention, so retained job delivery summaries can outlive the raw receipt evidence; this is intentional and documented. Cleanup orders every bounded batch deterministically and deletes messaging-origin AI runs only after excluding runs still referenced by active jobs; unrelated assistant runs are never selected. Critical worker state changes (generation failure, acceptance, delivery failure, gate deferral) write audit evidence in the same database transaction as the state change. Audit events carry identifiers and bounded enum codes, never message bodies, phone numbers, tokens or prompts.
- Logs: never include bot tokens, access tokens, verify tokens, phone numbers or message text. Telegram request URLs contain the bot token; HTTP client log records are redacted in the API and worker, and the worker suppresses HTTP client logging.

## Controlled rollout gates

- Messaging is disabled by default. Enable Telegram and WhatsApp independently only after operator review. In production, WhatsApp additionally requires `MESSAGING_WHATSAPP_ROLLOUT_ACKNOWLEDGED=true` and a reviewed comma-separated `MESSAGING_WHATSAPP_CONSENT_CATEGORIES` value; the application refuses to start otherwise.
- Telegram bots cannot initiate a private chat with an arbitrary phone number: the user must first message the bot or complete `/link` pairing. A WhatsApp phone-number ID is the business sender, not the recipient.
- No unofficial personal-account automation is supported. Use the official Telegram Bot API and WhatsApp Cloud API only.
- Opt-out is immediate: `/stop` and `/optout` cancel queued work and revoke the link; `/unlink confirm` remains the explicit disconnect command. Re-consent requires a fresh pairing flow. Provide an operator-run human escalation/support route before enabling automated replies.
- Do not make live provider sends in CI. Automated tests use mocked transports only. Any staging/live test requires controlled provider accounts, recipient consent and explicit operator authorization.
- Before rollout, verify the actual Telegram bot token/webhook secret, Meta token scopes, phone-number ID, app secret, verify token, webhook subscription and supported Graph API version/expiration. Rotate credentials and recheck webhook health after any change.
- Proxy, tracing and error-reporting configuration must redact provider token URL paths, verify tokens, app secrets and query strings. Do not enable request-body capture for webhook or provider endpoints.
- Smoke test in staging, in this order: install/configure -> webhook challenge/secret -> AI readiness -> pair -> send -> receive reply -> delivery/read receipt -> disconnect/stop -> duplicate webhook replay -> worker restart -> provider timeout -> 429. Confirm no automatic resend after uncertain state.

## P2 roadmap status

- **P2-01 manual resend / cancellation**: implemented but disabled by default (`MESSAGING_RESEND_ENABLED=false`, `MESSAGING_CANCEL_ENABLED=false`). Resend requires an uncertain/failed original, explicit duplicate acknowledgement, the same immutable binding/installation/generation/recipient and current policy/window; it creates a new child job. Cancellation is limited to work before provider delivery starts.
- **P2-02 unified assistant/RAG/memory, P2-03 phone commands/MCP/approval, P2-04 app/scheduled notifications, P2-05 WhatsApp templates, P2-06 media, P2-07 additional providers**: not enabled in this build. They remain default-deny and require their own flags, consent/authorization tests, provider validation and rollout gates before exposure.

## Security limits and non-goals

- Telegram private-chat sender validation and WhatsApp signature/phone-id checks are required positive controls; do not disable them.
- Pairing is possession plus browser confirmation. A forwarded token cannot activate a link without the authenticated owner confirming the masked remote identity.
- No exactly-once guarantee across external providers. The module guarantees at-most-one automatic send attempt after ambiguity.
- No arbitrary tool/MCP/workflow execution from phone text. The default path is text-only AI generation plus the small `/help`, `/status` and `/ask` commands.
- `commands.py` is the typed command allowlist. Plain text and `/ask` can request inference; `/help` and `/status` are read-only; `/unlink` changes state only with the exact `/unlink confirm` phrase from the currently linked account. The inbox event key makes that action replay-safe and it is audited. Command text or generated AI output never selects arbitrary application actions.
- Local-only processing policy blocks external messaging delivery. Provider terms and template approval requirements still apply.

## P1 operation and rollout limits

The default remains disabled. Revision `0022` scopes durable events and delivery correlations to the verified provider account, quarantines ambiguous historical rows, and fences sends to their installation generation and recipient binding. Receipts persist before correlation and reconcile after acceptance and during worker recovery. These controls do not certify provider terms, sustained-load behavior, or a production rollout.

- Start Compose messaging explicitly with `docker compose --project-directory . -f infra/docker-compose.yml --profile messaging up messaging-worker`. The ordinary `worker` profile starts only Celery. A disabled messaging worker exits successfully without opening connections.
- API and messaging worker share one Compose environment mapping for provider credentials, inference policy, trusted endpoints, credentials key, limits and retention. Celery does not receive provider tokens. Keep `AI_TRUSTED_INFERENCE_ENDPOINTS` explicit for private inference hostnames/IPs. The worker requires `endpoint_is_local`, even under `cloud_allowed`.
- Set `MESSAGING_PUBLIC_BASE_URL` to the public HTTPS API origin. The UI never derives callbacks from the SPA origin. A missing origin leaves callback copying unavailable.
- Pairing retains the original expiry across phone proof and browser confirmation. Revision 0018 expires legacy unconfirmed requests because their event time/generation cannot be recovered safely; users generate a new request. Confirmation uses the phone event time, not browser time, for the WhatsApp window. Existing linked users and message history are preserved. Downgrade removes proof columns; expired requests remain expired.
- The bridge deliberately allows one link per owner/provider. Choose an explicit installation when multiple accounts exist. Disconnect cancels queued work and retains history; reconnect replaces the inactive binding. Deleting an application user still follows existing foreign-key cascades.
- `/help`, `/status`, `/ask <question>` and `/unlink confirm` are supported. Unknown commands and empty `/ask` show help instead of executing inference. `/unlink confirm` requires an authenticated provider event from the linked phone, stops new work and retains history. In-flight external calls cannot be recalled.
- Publish an active owner-owned text prompt with key `messaging`, provider `openai_compatible`, and `{{ user_message }}` in its user template. The variable is prohibited in the system template. Readiness reports only safe setup codes; its explicit inference test sends fixed test text to the existing gateway and never sends a phone message.
- Templates, voice, RAG, cross-message memory, phone application commands and application/workflow writes are unavailable. They require separate consent/authorization and end-to-end acceptance coverage. No arbitrary phone text invokes a tool or administrative action.
- `MESSAGING_PER_INSTALLATION_RATE_LIMIT` bounds admission per minute. `MESSAGING_PER_OWNER_DAILY_LIMIT` counts inbound and outbound jobs across providers. `MESSAGING_GLOBAL_PENDING_LIMIT` rejects admission when the active queue reaches its configured soft ceiling; concurrent transactions can briefly exceed it. Saturated webhooks return 503 for provider replay instead of acknowledging discarded content; owner and link quota outcomes remain durable throttles. Locks use owner → installation → link order; legacy accounts use a provider-scoped transaction advisory lock. Owner locking serializes the daily quota across providers. FIFO is per link; deferred work does not block other links. `MESSAGING_MAX_QUEUE_AGE_SECONDS` bounds pending/ready work.
- Webhook batches persist one short transaction per event, in deterministic address/event order. No owner lock spans another owner's work: an installed generation is rechecked inside each transaction, and a later sibling failure leaves earlier committed events replayable. Durable inbox dedupe is scoped to the verified installation account; the `legacy` sentinel is never a wildcard for explicit accounts, and quarantined ambiguous rows are matched only by their verified installation. Active phone-address uniqueness intentionally remains global per provider (`provider`, `address`) rather than per account until a tenant-aware identity migration is reviewed; do not relax it in place.
- Throttled inbound text is durably recorded as dropped and is not retried. Its authenticated inbound timestamp still refreshes the contact window. Retention runs batches of at most 500 rows per table with `SKIP LOCKED`, including receipts; it does not delete shared AI runs or audit history.
- Recovery runs periodically rather than per claim. Database time fences claim writes and checks the immutable deadline before claim, retry and send; recovery leaves a live claim intact until its lease expires. Late provider acceptance remains correlated by the send token. With 1,000 retained terminal jobs, the PostgreSQL regression proves an idle claim executes one statement; maintenance executes separately. This is query-count evidence, not a throughput or latency claim. Production p95 latency, pool/memory and sustained-load benchmarking remain deployment validation.
- Local measured baseline (`backend/scripts/benchmark_messaging_queries.py`, disposable PostgreSQL, 1,000,000 terminal jobs, 10,000 active jobs, 500 owners, 10 repetitions, Intel i9-11900K/16 threads, 61 GiB RAM): claim p50 21.8 ms / p95 22.3 ms; owner daily quota 0.03/0.04 ms; installation minute quota 1.25/1.36 ms; link counts 1.21/1.58 ms; global active count 1.34/1.40 ms; admin diagnostics status group 64.7/66.3 ms. The candidate claim/link partial indexes were **not** adopted because they made the claim plan slower (p50 34.8 ms) at this cardinality; existing indexes remain. These are local measurements, not production SLOs or hardware-independent claims. Queue wait, oldest pending, oldest due-ready and unapplied-receipt lag are exported as metrics without identifying labels. SLOs should be set from deployment-specific measurements, including DB/Redis pool saturation, CPU/RSS and provider latency.
- Recovery locks at most 100 candidate rows per state transition per pass with `SKIP LOCKED`; cleanup runs at most 20 batches of 500 rows per table per maintenance pass. Messaging AI runs carry an explicit origin and are deleted after the configured message-content retention window; unrelated AI runs are excluded. Deleting the owning user follows the existing AI-run cascade. This cleanup is bounded and may leave backlog for the next pass.

### Worker monitoring

Worker heartbeat keys include hostname, PID and a random process identity. Heartbeats, recovery and cleanup run as independently supervised loops; a crashed heartbeat or maintenance loop is restarted with bounded backoff instead of silently stopping. Failed maintenance retries after 5–60 seconds rather than waiting for the next hourly pass. Heartbeat payloads record claim, recovery and cleanup progress, and health requires a recent heartbeat plus successful recovery, not merely the existence of a Redis key. Redis/DB failure eventually degrades health; a heartbeat does not prove provider availability or prompt readiness. Recoverable database outages leave work durable. SIGTERM stops claiming, drains in-flight work while the HTTP client remains open for up to 30 seconds, then allows a bounded cancellation grace, all inside Compose's 40-second stop period.

Set `MESSAGING_METRICS_PORT` to enable the worker's Prometheus endpoint (Compose: internal port 9108; no host publication). Scrape `messaging-worker:9108` from the trusted monitoring network; do not expose this unauthenticated metrics endpoint publicly. Collect API ingress metrics separately. Queue depth gauges cover active processing states only; terminal statuses are retained history and are not reset to zero on every heartbeat. Oldest queue age, generation/delivery latency, failures, cleanup and uncertain sends use bounded labels. Multiple replicas expose the same database queue gauges, so aggregate those with `max`, not `sum`.

Health is split into feature enablement, processing policy, local inference readiness, worker heartbeat, oldest active queue age, and per-provider credential, webhook, link and window states. Each user channel exposes the health, webhook status, operation state and observation staleness of its selected installation; an unhealthy or mismatched unrelated installation does not mark that user's linked channel as broken. Provider-wide aggregates remain administrative diagnostic data. Normal health requests read bounded or aggregate database state without decrypting credentials or contacting providers. Explicit administrator credential and webhook tests perform network probes through a managed per-loop HTTP client. Worker health requires a recent heartbeat and recent recovery progress; heartbeats alone do not prove provider availability or prompt readiness. All worker replicas use a hierarchical Redis send gate: a global emergency token bucket (`MESSAGING_GLOBAL_SEND_RATE_PER_SECOND`), a per-verified-account bucket and circuit (`MESSAGING_PROVIDER_SEND_RATE_PER_SECOND`), and per-recipient pacing (`MESSAGING_RECIPIENT_SEND_RATE_PER_SECOND`). Redis keys hash the non-secret provider/account/recipient scope and use Cluster hash tags; raw phone numbers and tokens are never used as keys. Transient transport/server failures open only the affected account circuit (five failures in 60 seconds, 30-second open, then one bounded half-open probe). Provider 429s set only the affected account cooldown honoring `Retry-After`; permanent recipient and auth rejections never open a shared breaker. A Redis gate outage fails closed before any provider call and before the final binding/credential fence. Gate deferrals respect the queue deadline and are safely retryable, not uncertain. The API and worker HTTPX loggers redact token URLs before records reach handlers. Compose starts the messaging worker after successful migrations and allows 30 seconds to drain inside its 40-second stop grace period.

Suggested alerts: `max(messaging_oldest_pending_seconds) > 300` for 5 minutes; `increase(messaging_uncertain_total[5m]) > 0`; missing worker scrape (`up == 0`) for 2 minutes; webhook status `mismatch`. For backlog inspect database/Redis health, local inference readiness, provider 429s and installation state. For uncertainty inspect the phone/provider dashboard before any explicit resend using a new request ID. Do not automatically resend uncertain jobs.

### Provider verification

Checked official docs on 2026-11-30: [Telegram Bot API](https://core.telegram.org/bots/api), [WhatsApp Business Messaging Policy](https://whatsappbusiness.com/policy/), [Graph version schedule](https://developers.facebook.com/docs/graph-api/changelog/versions/), [Graph version response header](https://developers.facebook.com/docs/graph-api/guides/debugging/), and [Meta platform terms index](https://whatsappbusiness.com/terms-and-conditions/). Meta permits free-form replies only within 24 hours of a user message; the bridge uses the authenticated event timestamp and a configurable safety margin inside that fixed cap. Approved templates are not implemented. The bridge uses the official Cloud API only; personal-account automation is unsupported.

Select an available Graph API version explicitly for each installation or the legacy environment account. At installation/rotation and in the read-only credential probe, the `facebook-api-version` response header must match the requested version; Meta can silently upgrade expired versions. Recheck the [version schedule](https://developers.facebook.com/docs/graph-api/changelog/versions/) before rotation and expiry. Existing installations are not automatically rotated.

Before enabling WhatsApp for a particular business and jurisdiction, the operator must confirm business verification, recipient opt-in and opt-out handling, a published privacy policy, and a prompt human support escalation path for automated replies. Review the applicable platform, Cloud API, AI-provider, data-use, and regional terms with the business's counsel. The legal terms links redirected to a blocked login page during this review, so current contractual eligibility (including AI restrictions and regional exceptions) could not be verified here. API access and passing code tests are not permission or compliance certification. WhatsApp remains disabled by default. Provider HTTP tests use mocked transports; no automated test contacts a real phone or bot.

## Provider extension boundary

`adapters.py` defines an immutable typed adapter record with normalization, raw-payload authentication, read-only probe, and send callables. Both installed adapters delegate to the established wire functions in `providers.py`. Optional `WebhookSetup` exposes Telegram configure/inspect operations; its configure operation builds an installation-specific callback from the server-validated HTTPS origin and a canonical UUID. WhatsApp setup is manual and explicitly absent from this capability. Receipt support is declared separately; receipt persistence stays in the durable queue layer.

A new provider needs its wire implementation, registry entry, public `Provider` contract, authenticated webhook entry point and provider-specific constraint review. Registry enumeration supplies channel listing and health; the inbox, queue and AI pipeline consume normalized records without another provider branch. Keep network clients injected, hosts fixed or server-validated, timeouts bounded, and transport errors within `TransportErrorCode`. Registering an adapter never grants tenant access, installs credentials, enables a feature or authorizes a send. Run normalization/authentication/mock HTTP tests, then the installation-isolation and queue suites before exposing a new provider.

Credential ownership is centralized in `installations.py`: one dataclass serializer/deserializer, one encryption boundary, and one link-to-current-generation resolver shared by API and worker. An explicit installation with missing ciphertext fails with a sanitized unavailable error; it never borrows environment credentials. `policies.py` owns eligibility, customer-window and deployment processing-policy checks. Provider wire code imports neither database models nor AI services. `pairing.py` owns proof/confirmation; `admission.py` owns admission locks; `supervisor.py` owns worker lifecycle. Provider credentials and resolved-installation objects redact their representations. The legacy wire helpers remain available for existing callers/tests.

### Safe administrator diagnostics

`GET /api/v1/messaging/diagnostics` requires the existing authenticated administrator dependency and inherits the messaging feature gate and no-store headers. The admin section polls only while the page is visible. Its response contains only processing-state counts, oldest active queue age, and counts of error codes on jobs created in the last 24 hours. It selects neither message/reply text nor user, phone, installation, event or provider-message identifiers. Unknown legacy error strings become `other` before serialization; frontend labels use the generated error-code contract. Counts include retained terminal history; retention affects these counts. This is deployment-wide operational access, not a tenant-user reporting API.

## Threat boundaries and rollout assumptions

This template assumes internet-facing provider callbacks, untrusted remote message content, a trusted deployment administrator, and application-user authorization for phone linking and sends. Installations are explicitly scoped: `deployment` (legacy behavior, visible to authenticated users), `personal` (owner only), or `organization` (current organization membership required). Existing installations default to `deployment` and are never silently attributed to an organization. Organization installation management requires an owner/admin membership of that organization, not deployment admin status alone. Jobs persist an immutable owner, tenant, organization, project, policy and installation-generation snapshot, and the current organization policy and membership are rechecked at generation and egress. No hosting-specific exposure or compliance certification is inferred.

| Boundary / asset | Realistic abuse | Existing control and evidence | Remaining gate / detection |
| --- | --- | --- | --- |
| Internet → webhooks; queue integrity | Forged signatures, replay, malformed or excessive batches, multi-phone confusion | Raw-byte authentication, bounded envelope parsing, installation-scoped dedupe and durable receipt reconciliation in `providers.py`, `router.py` and `service.py`; ambiguous legacy correlations are quarantined by migration `0022`. One Meta app callback verifies the app secret once, then routes only phone IDs belonging to that verified app; unknown phones inside a valid app are durably ignored instead of rejecting known traffic. Installation-specific callbacks retain the single-account contract. Telegram explicit callbacks compare the secret digest before decrypting credentials. | Watch rejected, duplicate and ignored-partition outcomes. Meta callback setup/subscription still requires operator configuration and provider-side validation. |
| Phone → owner account; private data | Stolen/forwarded pair command or prompt injection | Browser confirmation, owner eligibility, provider-account scope, explicit installation scope, expiry and installation generation in `pairing.py`; sends recheck owner/link/installation, current membership and organization policy under locks and fence the final transition in `worker.py`. | Remote text grants no tool or administrative authority. A `local_only` organization cannot send external messages even when inference is local. Receipts and `/unlink confirm` remain administrative handling independent of AI generation. |
| Browser → application API; credentials | Nonadmin provisioning, CSRF, secret echo or wrong-owner history | `admin_user`, authenticated owner queries, existing global CSRF handling and sanitized validation errors; typed no-store diagnostics | Deployment admins are trusted for global operations. Diagnostics must never add row drill-down/content fields without a new authorization review. |
| API/worker → PostgreSQL/Redis; state | Cross-account key collision, stale lease, quota race or forged liveness | Owner/install/link lock ordering, scoped uniqueness, `SKIP LOCKED`, generations, send-attempt tokens and process-specific expiring heartbeat in `admission.py`, `service.py`, `worker.py`, `supervisor.py`. | Redis liveness is not delivery proof. Production queue/load measurements remain necessary. |
| Worker → provider/AI; secrets and delivery | Token leakage, SSRF, duplicate delivery, unauthorized data egress | Fixed provider hosts, validated callback origin, injected HTTP clients, the shared redacting log filter, existing gateway and conservative uncertain-send handling | Review deployment proxy/telemetry logs and provider terms. Never infer exactly-once external execution. |
| Database/backups → operator; credential confidentiality | Loss/theft of encryption key or restoration of already-sent jobs | Dedicated messaging key and existing integration cipher in `installations.py`; bounded content retention | Protect database backups and key backups separately. Restore offline and reconcile sent/uncertain jobs before workers resume. |

The highest-impact assets are provider credentials, the correct owner-to-phone binding, private AI output and the integrity of delivery/approval history. Anonymous internet senders can submit webhook bytes; linked phone holders can submit untrusted text; ordinary users can manage only their own links. None is trusted as a deployment admin or database operator. A compromised deployment administrator, provider account, host or encryption key crosses a stronger trust boundary and requires operational incident response.

## Credential and disaster-recovery runbook

1. **Provision:** keep messaging disabled until deployment-specific P1 and provider validation gates pass. Use a dedicated random `MESSAGING_CREDENTIAL_KEY`, set the public HTTPS API origin, configure provider credentials, and verify the actual remote identity. Telegram webhook configure/inspect is available to administrators; Meta webhook verification and subscription remain an operator action. A successful credential probe alone does not establish webhook health.
2. **Back up:** take encrypted PostgreSQL backups that include installations, links, proofs, inbox, receipts, jobs and referenced AI/audit records. Back up the messaging encryption key separately in the deployment secret manager with restricted recovery access. Losing that key makes encrypted credentials unrecoverable; restoring ciphertext without its matching key does not repair it. Do not put keys in tickets, command arguments, logs or repository files.
3. **Rotate provider credentials:** the application verifies new credentials against the same remote bot/phone and uses an expected generation to prevent stale concurrent rotations. A successful rotation advances the generation, invalidates old proofs, marks links for repair and cancels unsent work. Recheck webhook health. Treat in-flight external calls as potentially accepted. Revoke compromised credentials at the provider as well as locally.
4. **Rotate the encryption key offline:** there is no online multi-key/keyring migration command. Pause intake and stop all API/worker writers; record queue/provider state and take matching encrypted database/key backups. In an operator-controlled, tested maintenance transaction, decrypt every non-null installation credential with `IntegrationSecretCipher(old_key)`, verify every payload, and re-encrypt it with `IntegrationSecretCipher(new_key)` before committing any replacement. Abort the entire transaction on any decryption/validation failure. Keep credentials and both keys in memory via the secret manager, never printed. Configure every reader with the new key before resuming, then probe installations. Rehearse this on a restored disposable database. Do not merely change the environment key. Roll back ciphertext and key together while writers remain paused if verification fails.
5. **Revoke:** revoke the installation locally, cancel unsent work and review the audit trail. Telegram remote webhook removal is attempted only when the configured callback matches the provider's current webhook; Meta removal is operator-managed. Revoked account identities remain reserved to prevent duplicate active installation. Old plaintext backups or old tokens do not become safe because application rows changed.
6. **Restore:** restore into an isolated environment with messaging disabled and outbound networking restricted. Restore the matching key and schema revisions, verify credential decryption without sending, and compare provider state with restored jobs. A backup may predate a successful provider call; mark potentially accepted attempts uncertain and investigate them before restarting workers. Never reset all jobs to pending, replay the inbox wholesale, or blindly resend a restored queue. Resume only after ownership, policy, credentials, generations, window eligibility and external delivery reconciliation are checked.

Data ownership: pairing commands are returned once and stored as digests; proof metadata expires; phone addresses and message bodies remain sensitive database content; inbox rows retain metadata longer than message content; receipts, terminal jobs and messaging-origin AI runs follow bounded cleanup. Integration audit records retain their separate lineage and policy. Disconnect retains operational history until retention; user deletion follows current cascades and removes only that owner's links/jobs while other owners' rows remain isolated. Use the existing account lifecycle export/deletion contract for owner requests, and cover provider copies and encrypted backups in the operator process. Credentials are encrypted at rest, but message text and replies are not application-layer encrypted; protect them with database, backup and filesystem encryption and restrict operator access. A complete data-subject deletion review must cover backups, logs and provider retention as well as messaging tables.

`accepted` records provider acceptance, `delivered`/`read` describe authenticated provider reports, and `uncertain` means delivery cannot safely be inferred. Receipts can arrive before acceptance and remain unapplied until their installation-scoped provider message ID is recorded; periodic reconciliation retries correlation. A read can arrive before delivered: the strongest status is preserved while the earliest proven delivered timestamp is still recorded from the later delivered evidence. If Meta supplies `recipient_id`, it must match the immutable job recipient before evidence is applied. Contradictory failure evidence does not regress `read`, and the conflict is retained for review. Admission quotas are application protections, not a representation of official provider throughput or an entitlement to exceed provider limits.

Voice transcription, opt-in memory, RAG, MCP and workflow/write commands remain unavailable. Future work must reuse the existing speech/AI/agent services, enforce owner/installation/link isolation and data egress policy, and bind explicit approvals to immutable arguments before exposing any side effect. Adapter registration and an LLM response are never authorization.
