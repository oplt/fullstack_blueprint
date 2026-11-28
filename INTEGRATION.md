### **P0-02 — Speech router is not registered**
Critical
**File:** [backend/modules/ai/router.py]
You have added the speech router file, but the main AI router does not import or include it.
The frontend calls:
```
POST /api/v1/ai/audio/transcriptions
```

However, that endpoint is not currently registered.

#### **Fix**
Add the import:
```
from backend.modules.ai.speech.router import router as speech_router
```
Add this at the bottom of the existing router registrations:

```
router.include_router(speech_router)
```

Your speech service already checks `STT_ENABLED`, so the endpoint will return 404 when the feature is disabled.

Verify registration:

```
curl -s http://localhost:8000/openapi.json \
  | jq '.paths | keys[] | select(contains("transcriptions"))'
```

Expected result:

```
"/api/v1/ai/audio/transcriptions"
```

### **P0-03 — Incorrect location of the shared recording hook**

Build blocker

**Current location:**

```
frontend/src/features/shared/speech/useInlineVoice.ts
```

**Expected location:**

```
frontend/src/shared/speech/useInlineVoice.ts
```

Inside `ChatComposer.tsx`, the import is:

```
import { useInlineVoice } from "@/shared/speech/useInlineVoice";
```

That path does not exist in the current source tree.

The production PWA build confirmed this exact error:

```
[UNLOADABLE_DEPENDENCY]
Could not load src/shared/speech/useInlineVoice
```

#### **Fix**

From the repository root:

```
mkdir -p frontend/src/shared/speech

git mv \
  frontend/src/features/shared/speech/useInlineVoice.ts \
  frontend/src/shared/speech/useInlineVoice.ts
```

Do not modify the import in `ChatComposer.tsx`.

Moving the hook into `src/shared` also avoids violating your existing cross-feature dependency restrictions.

### **P0-04 — Missing shared speech API adapter**

Build blocker

Inside `useInlineVoice.ts`:

```
import { transcribeAudio } from "@/api/speech";
```

But this file does not exist:

```
frontend/src/api/speech.ts
```

Instead, the implementation currently exists at:

```
frontend/src/features/speech/api.ts
```

There is another copy inside the extracted ZIP directory.

#### **Fix**

For a clean shared architecture, use the following location:

```
frontend/src/shared/speech/api.ts
```

Move the existing file:

```
git mv \
  frontend/src/features/speech/api.ts \
  frontend/src/shared/speech/api.ts
```

In `frontend/src/shared/speech/useInlineVoice.ts`, change the import to:

```
import { transcribeAudio } from "./api";
```

In `frontend/src/features/speech/hooks/useTranscription.ts`, change the import to:

```
import { transcribeAudio } from "@/shared/speech/api";
```

Also update any other imports referencing the old API file.

This is preferable to having several independent implementations of the same API request.

### **P0-05 — Duplicated source code from the extracted ZIP**

You accidentally committed the entire extracted package under:

```
frontend/fullstack_blueprint_inline_chat/
```

It contains another copy of the chat components, recording hook, API adapter, CSS and integration script.

**frontend/**

src/

Keep

~~fullstack_blueprint_inline_chat/~~

frontend/src/api/speech.ts

frontend/src/features/ai/workspace/

frontend/src/shared/speech/

README.md

apply_chat_integration.py

chat-design.css.append

#### **Fix**

Once the previous source-file moves are completed:

```
git rm -r frontend/fullstack_blueprint_inline_chat
```

The actual chat CSS already exists in `frontend/src/index.css`, so there is no need to keep the separate CSS append file.

### **P0-06 — Frontend and backend feature flags are inconsistent**

**File:** `frontend/src/features/ai/AiStudioPage.tsx`

Current code:

```
speechEnabled={
    platform?.available_features?.includes("speech") === true ||
    import.meta.env.VITE_STT_ENABLED === "true"
}
```

Problems:

- Speech is not integrated into the backend's capability metadata.
- `VITE_STT_ENABLED` is not declared in the committed frontend environment example.
- A frontend build-time flag can show the microphone even when the backend feature is disabled.
- Changing backend settings may require unnecessarily rebuilding the frontend to synchronize the UI.

#### **Fix**

Register speech availability in the existing backend capability system, with AI as a prerequisite.

The backend should expose speech availability only when the relevant conditions are satisfied:

```
settings.AI_ENABLEDand settings.STT_ENABLEDand bool(settings.OPENAI_API_KEY)
```

The current user's platform module permissions must also be respected.

Then simplify `AiStudioPage.tsx`:

```
const speechEnabled =
    platform?.available_features?.includes("speech") === true;
```

```
<AiChatWindow speechEnabled={speechEnabled} />
```

Remove the `VITE_STT_ENABLED` fallback after implementing backend metadata support.

Backend configuration should be the single source of truth.

### **P0-07 — Design system violations**

The GitHub Actions design validation reports exactly two issues.

**File:** `frontend/src/features/speech/components/AudioRecorder.tsx`

| Line | Current                             | Correction                              |
| ---- | ----------------------------------- | --------------------------------------- |
| 34   | `grid gap-3`                        | `grid gap-ui-sm`                        |
| 42   | `flex flex-wrap items-center gap-2` | `flex flex-wrap items-center gap-ui-xs` |

These are violations of your `DS-006` rule.

Replace both classes and execute:

```
cd frontend
npm run design:check
```

### **P0-08 — Secret scanning failure**

Gitleaks detected two potential secrets in:

```
.audit-artifacts/rag-evaluation.json
```

Locations:

- Line 117
- Line 353

Detection rule: `generic-api-key`.

I cannot confirm from the redacted CI findings whether these are real credentials or false positives.

#### **Fix**

Inspect both findings privately. If they contain real credentials, revoke and rotate them immediately, then remove the sensitive data from Git history as appropriate.

Generated audit artifacts should generally not be committed.

Add to the root `.gitignore`:

```
.audit-artifacts/
```

Remove the tracked artifacts without deleting your local copies:

```
git rm -r --cached .audit-artifacts
```

Do not simply suppress the Gitleaks findings. Removing a file in a new commit does not erase a credential already committed to Git history.

## **3. Backend bugs, security issues and bottlenecks**


### **BE-01 — Server-side recording duration is not limited**

**File:** `backend/modules/ai/speech/service.py`

Currently, only the frontend enforces the 60-second recording limit.

The backend validates the file size:

```
audio = await file.read(settings.STT_MAX_AUDIO_BYTES + 1)
```

A malicious user can bypass the frontend and submit a compressed audio file containing a much longer recording while remaining below the 5 MiB limit.

**Recommended solution:** use FFmpeg/ffprobe rather than writing your own audio inspection library.

For local Ubuntu/Debian development:

```
sudo apt install ffmpeg
```

For production, install FFmpeg in the runtime stage of `infra/backend.Dockerfile`.

Use bounded, isolated media inspection and decoding to verify:

- Maximum decoded duration: 60 seconds.
- At least one valid audio stream.
- No unsupported video streams.
- Supported codecs and containers.
- Reasonable channel count and sample rate.
- Processing time and output limits.

Do not rely exclusively on the duration reported in container metadata. Browser-generated WebM files may lack reliable duration metadata.

### **BE-02 — Audio validation is insufficient**

**File:** `backend/modules/ai/speech/service.py`

Current validation:

```
if audio.startswith(_WEBM):    return "recording.webm", "audio/webm"
```

An arbitrary file beginning with those four bytes passes the initial validation.

The same limitation applies to MP4, WAV and OGG.

In fact, your existing unit test uses:

```
content = b"\x1a\x45\xdf\xa3sample"
```

This is not a valid recording.

**Fix:** retain signature validation as a fast prefilter, but perform actual media inspection before sending the file to OpenAI.

Use real, short audio fixtures for the tests.

### **BE-03 — No speech-specific cost protection**

**File:** `backend/modules/ai/speech/router.py`

Currently, speech uses:

```
Depends(enforce_ai_generation_rate_limit)
```

This is the same rate limit used by ordinary AI generation.

A voice interaction can therefore consume the shared allowance twice: once for transcription and once for AI generation.

The existing limiter also uses a combined user/IP key rather than a dedicated audio usage budget.

Add a speech-specific dependency and reuse `backend/core/rate_limit.py`.

Suggested starting settings:

```
STT_RATE_LIMIT_REQUESTS: int = 10STT_RATE_LIMIT_WINDOW_SECONDS: int = 60STT_MAX_CONCURRENT_REQUESTS: int = 4STT_DAILY_AUDIO_SECONDS_PER_USER: int = 1800
```

These are proposed defaults and should be adjusted according to expected traffic and provider costs.

Enforce audio-duration quotas using server-validated durations, not durations reported by the browser. For multi-tenant deployments, also enforce organization-level quotas and distributed concurrency limits through Redis.

### **BE-04 — Unnecessary HTTP client creation**

**File:** `backend/modules/ai/speech/providers/openai.py`

Current implementation:

```
async with httpx.AsyncClient(    timeout=settings.AI_REQUEST_TIMEOUT_SECONDS) as client:
```

A new HTTP client is created and closed for each transcription.

This prevents effective reuse of HTTP connections across transcription requests and can introduce unnecessary connection establishment latency.

Your repository already has a shared HTTP client implementation:

```
backend/modules/ai/providers/common.py
```

Specifically:

```
_provider_http_client(base_url)
```

And an existing cleanup function:

```
close_ai_provider_http_clients()
```

**Fix:** expose a supported shared provider HTTP client interface and reuse it for transcription.

Avoid introducing another HTTP pooling implementation.

### **BE-05 — Existing AI reliability architecture is bypassed**

Your repository already implements:

- `CircuitBreaker`
- `ProviderConcurrency`
- `RetryPolicy`
- `execute_provider_call()`

These are located in:

```
backend/modules/ai/reliability.py
```

The speech provider currently bypasses all of them.

During an OpenAI outage or heavy concurrent traffic, speech requests can continue reaching an unavailable provider.

Integrate speech with the existing reliability layer, using a separate speech concurrency budget where appropriate.

**Important:** do not blindly enable automatic retries for transcription requests. A request that reached the provider before a connection failure could incur duplicate charges. Retry only failures known to be safe to retry.

### **BE-06 — Provider errors can be misleading**

Current code maps all provider HTTP 400 and 422 responses to:

```
Speech provider could not decode this recording
```

However, such responses can also result from invalid model configuration, unsupported parameters or other request validation failures.

Use consistent error codes:

| Condition                       | Application status |
| ------------------------------- | ------------------ |
| Empty recording                 | 422                |
| Invalid media format            | 415                |
| Recording too large             | 413                |
| Recording too long              | 422                |
| Provider not configured         | 503                |
| Rate limit reached              | 429                |
| Provider timeout                | 504                |
| Provider authentication failure | 503                |
| Unexpected provider failure     | 502                |

Reuse the existing AI error classification infrastructure. Do not expose raw provider responses or credentials to the frontend.

### **BE-07 — Missing observability**

Your app already has Prometheus and OpenTelemetry infrastructure.

Add speech metrics using the existing instrumentation.

| Metric                          | Purpose                         |
| ------------------------------- | ------------------------------- |
| `stt_requests_total`            | Request volume and success rate |
| `stt_request_duration_seconds`  | End-to-end latency              |
| `stt_provider_duration_seconds` | Provider latency                |
| `stt_audio_duration_seconds`    | Audio processing volume         |
| `stt_audio_size_bytes`          | Upload size                     |
| `stt_active_requests`           | Concurrent processing           |
| `stt_errors_total`              | Error classification            |

Do not use user IDs, transcript content or filenames as metric labels. Never log raw audio or transcripts by default.

### **BE-08 — Browser cancellation does not guarantee backend cancellation**

The frontend correctly uses an `AbortController`.

However, the backend speech route does not explicitly monitor whether the client has disconnected during transcription.

If the user cancels the request, the provider might continue processing it.

Use your existing asynchronous cancellation patterns to terminate local processing when the client disconnects. Cancellation after audio has reached an external provider cannot guarantee that the provider stops processing or charging for it.

## **4. Frontend bugs and bottlenecks**

| ID    | Issue                                   | Severity           |
| ----- | --------------------------------------- | ------------------ |
| FE-01 | Two independent recording hooks         | High               |
| FE-02 | Two different speech state machines     | Medium             |
| FE-03 | Hidden waveform initialization risk     | Medium             |
| FE-04 | Recording duration policy inconsistency | Medium             |
| FE-05 | Excessive timer-driven React updates    | Medium             |
| FE-06 | Possible duplicate transcription events | Medium             |
| FE-07 | Unbounded conversation state            | Medium             |
| FE-08 | Silent transcript truncation            | Medium             |
| FE-09 | Generic error messages                  | Medium             |
| FE-10 | Missing internationalization            | Medium             |
| FE-11 | No actual attachment integration        | Feature limitation |
| FE-12 | No multi-turn conversation context      | Feature limitation |

### **FE-01 — Two independent recording implementations**

You currently have both:

```
features/shared/speech/useInlineVoice.ts
features/speech/hooks/useAudioRecorder.ts
```

Both manage WaveSurfer instances, microphone permissions, recording events, timers and resource cleanup.

Maintaining both versions is unnecessary and increases the probability of lifecycle bugs.

I recommend retaining the inline UI you liked, while consolidating the recording logic.

Current architecture

**ChatComposer**

useInlineVoice

WaveSurfer

**AudioRecorder**

useAudioRecorder

WaveSurfer

Recommended architecture

Recording should produce an audio `Blob`. Transcription should be a separate operation that consumes the blob. This allows both inline chat and other voice-enabled text fields to reuse the same recording implementation.

### **FE-02 — Recording states should be standardized**

Currently, the two recording hooks define different states.

Use one shared state model:

```
export type SpeechStatus =
    | "idle"
    | "requesting"
    | "recording"
    | "paused"
    | "stopping"
    | "recorded"
    | "transcribing"
    | "error";
```

No additional state-machine library is necessary. A small reducer or explicit state transitions are sufficient.

### **FE-03 — Waveform may initialize inside a hidden container**

**Files:**

```
ChatComposer.tsx
useInlineVoice.ts
```

Your waveform container is initially hidden using:

```
<div hidden={!recording}>
```

The recording hook then executes:

```
setStatus("requesting");

const wave = WaveSurfer.create({
    container,
    // ...
});
```

React state updates do not synchronously commit DOM changes. WaveSurfer may initialize before its container becomes visible, potentially causing incorrect dimensions or waveform rendering problems.

**Fix:** initialize the recorder after the recording container has mounted and become visible. Use an effect with appropriate cleanup or an explicit mounted recording component.

Also give the waveform a defined available width in `index.css`:

```
.ui-ai-chat-waveform {
    width: 100%;
    max-width: var(--chat-waveform-max-width);
    min-height: var(--chat-waveform-height);
}
```

This is a source-level lifecycle risk; I have not reproduced it in a live browser.

### **FE-04 — Recording limit continues running during pause**

Current implementation:

```
current.timer = setTimeout(stop, MAX_MS);
```

This timer continues while the recording is paused.

That means a recording can terminate after 60 seconds of wall-clock time even when the actual audio duration is substantially shorter.

Choose explicit limits for both recorded audio duration and total session duration.

| Limit                    | Suggested value |
| ------------------------ | --------------- |
| Actual recorded audio    | 60 seconds      |
| Total microphone session | 120 seconds     |
| Audio size               | 5 MiB           |

Use WaveSurfer's recording progress to enforce the first limit, a separate session deadline for the second, and backend validation as the authoritative control.

### **FE-05 — Unnecessary React rendering during recording**

Current code:

```
recorder.on("record-progress", (ms) => {
    if (active.current === current) {
        setElapsedMs(ms);
    }
});
```

The UI only displays whole seconds, but this updates React state for every progress event.

WaveSurfer already handles waveform rendering independently.

Instead, update the displayed timer only when the displayed second changes:

```
recorder.on("record-progress", (ms) => {
    if (active.current !== current) return;

    const seconds = Math.floor(ms / 1000);

    setElapsedMs((previous) =>
        Math.floor(previous / 1000) === seconds
            ? previous
            : ms
    );
});
```

This avoids many unnecessary chat composer renders.

Also consider lazy-loading WaveSurfer when the user first activates the microphone, especially for deployments where speech is disabled.

### **FE-06 — Recording cleanup should be idempotent**

The inline hook calls:

```
session.recorder.stopMic();
session.wave.destroy();
```

from different cleanup paths.

There are also asynchronous operations during microphone permission requests, recording startup and transcription.

Add a session-level disposal guard:

```
type Session = {
    // Existing properties
    disposed: boolean;
    finishing: boolean;
};
```

Ensure each recording session can:

- Upload its audio at most once.
- Release its microphone tracks exactly once.
- Destroy its WaveSurfer instance safely.
- Ignore stale recording and transcription callbacks.
- Cancel pending operations on unmount.

Test rapid microphone clicks, cancellation during permission requests, device disconnection and navigating away while recording.

This is an area requiring lifecycle testing rather than an already demonstrated duplicate-upload bug.

### **FE-07 — Unbounded conversation history and streaming updates**

**File:** `AiChatWindow.tsx`

Every streamed text update maps over the entire message collection.

```
setMessages((items) =>
    items.map(/* update assistant message */)
);
```

The entire history is also automatically scrolled on each update.

For short conversations this is acceptable, but performance will degrade with longer conversations.

Recommended improvements:

- Batch text delta updates using `requestAnimationFrame`.
- Memoize completed message components.
- Keep streaming state separate from completed history.
- Only auto-scroll when the user is near the bottom.
- Bound local conversation history.
- Add a New Chat button.

Your existing `ConversationHistory` limits display height for large conversations, but it does not virtualize or bound the underlying message collection.

### **FE-08 — Transcript can be silently truncated**

**File:** `ChatComposer.tsx`

Current code:

```
onChange(next.slice(0, MAX_PROMPT));
```

If the typed prompt plus transcription exceeds 32,000 characters, the additional text is silently discarded.

Instead, notify the user when the limit is reached and preserve the transcription for editing rather than silently losing content.

### **FE-09 — Generic transcription error messages**

Current code:

```
catch {
    setError(
        "Could not transcribe the recording. Please try again."
    );
}
```

Your existing API client already provides structured `ApiError` information.

Reuse it to distinguish actionable failures.

| Error | UI message                                     |
| ----- | ---------------------------------------------- |
| 401   | Your session expired. Sign in again.           |
| 403   | Voice input is not available for your account. |
| 404   | Speech transcription is disabled.              |
| 413   | Recording exceeds the maximum size.            |
| 415   | Unsupported recording format.                  |
| 422   | Recording could not be processed.              |
| 429   | Transcription limit reached.                   |
| 503   | Speech service temporarily unavailable.        |
| 504   | Transcription timed out.                       |

Where appropriate, retain the recorded blob temporarily so that the user can retry a failed transcription without recording everything again. Clear it when the user cancels, leaves the page or completes transcription.

### **FE-10 — Internationalization is missing**

The new speech and chat components contain hardcoded English text.

Your frontend already includes `i18next` and `react-i18next`.

Move the UI text and accessibility labels into the existing translation infrastructure.

For example:

```
const { t } = useTranslation();

<Button aria-label={t("speech.record")}>
    <Mic />
</Button>
```

Recommended translation namespaces:

```
speech
ai.chat
```

The transcription provider itself supports multilingual input. The interface should support the application's configured languages independently.

### **FE-11 — Paperclip icon is not functional**

The paperclip currently displays a notice stating that attachments are unsupported.

That is preferable to pretending an upload occurred, but for production I would either hide the icon until the attachment capability exists or connect it to the existing authorized RAG document-selection flow.

Do not create an independent document upload infrastructure just for the chat window.

### **FE-12 — Chat is not actually conversational**

The existing endpoint:

```
POST /api/v1/ai/stream
```

accepts:

```
{
    "user_prompt": "...",
    "response_format": "text",
    "tools": []
}
```

It does not receive previous messages.

This means the following interaction cannot reliably work:

> User: Analyze Python frameworks.
>
> AI: Here is an analysis of Python frameworks...
>
> User: Which one of them is fastest?

The second request does not contain the first interaction's context.

The current UI explicitly discloses this limitation, so it is not hidden behavior. However, it significantly limits the usefulness of an AI chat window.

For a future extension, add a typed and bounded message-history contract to the existing streaming infrastructure, rather than concatenating conversation history into a large unstructured prompt.

## **5. Additional AI streaming issues**

The adapter `streamChat.ts` correctly handles the backend's dotted event names and snake_case fields.

However, two parallel streaming protocols still exist.

| Backend         | Original frontend workspace |
| --------------- | --------------------------- |
| `run.started`   | `run_started`               |
| `text.delta`    | `text_delta`                |
| `run.completed` | `run_completed`             |
| `run.failed`    | `run_failed`                |
| `run_id`        | `runId`                     |

Currently:

```
workspace/streaming.ts
workspace/types.ts
workspace/reducer.ts
workspace/streamChat.ts
```

contain overlapping streaming responsibilities.

I recommend standardizing the backend event contract and consuming it through one frontend adapter.

Do not maintain a separate streaming protocol exclusively for the new chat window.

Also, `AiChatWindow.tsx` currently uses independent state management instead of the existing workspace reducer. Consolidate those implementations after aligning their contracts.

## **6. Other CI failures discovered in the repository**

These failures are not necessarily caused by the speech module, but they were confirmed in the same commit's CI logs.

### **CI-01 — Backend formatting**

**File:**

```
backend/modules/ai/speech/providers/openai.py
```

Ruff identified one unformatted file.

Fix:

```
cd backend

uv run ruff format modules/ai/speech
uv run ruff check modules/ai/speech --fix
uv run ruff check .
```

### **CI-02 — Incorrect OpenAPI contract path**

**File:**

```
.github/workflows/api-contract.yml
```

Current workflow references:

```
--input frontend/src/api/generated/openapi.json
```

The actual file is:

```
frontend/src/lib/generated/openapi.json
```

Change the workflow to:

```
--input frontend/src/lib/generated/openapi.json
```

The frontend API generation scripts already reference the correct directory.

After registering the speech router, regenerate the API contracts:

```
cd frontend

npm run api:generate:all
npm run api:check
```

### **CI-03 — Docker uses an incompatible uv version**

**File:** `infra/backend.Dockerfile`

Current configuration:

```
FROM ghcr.io/astral-sh/uv:0.10 AS uv
```

Your backend requires:

```
required-version = ">=0.13.9"
```

GitHub Actions reports:

```
Required uv version >=0.13.9 does not match
the running version 0.10.12
```

Align the Docker image with the verified uv version required by the project.

For example, after confirming the corresponding container tag is available:

```
FROM ghcr.io/astral-sh/uv:0.13.9 AS uv
```

Prefer pinning a verified immutable image digest for production.

### **CI-04 — Three platform configuration tests fail**

GitHub Actions backend test results:

Passed

# **286**

Speech failures

# **5**

Platform failures

# **3**

The three additional failures occur in:

```
backend/tests/test_platform_config_service.py
```

Affected tests:

```
test_module_pack_resolves_its_catalog_modules
test_explicit_module_overrides_take_precedence_over_pack
test_module_pack_excludes_deployment_disabled_modules
```

The capability registry resolves fewer enabled modules than expected by the tests.

Inspect the test settings, capability dependencies and module-pack semantics before changing assertions. Do not weaken the tests simply to obtain a green CI result.

## **7. Recommended final directory architecture**

Considering your objective of minimizing code and maintaining precise module boundaries, this is the structure I would ultimately use.

### **Backend**

```
backend/
├── core/
│   ├── config.py
│   ├── features.py
│   └── rate_limit.py
└── modules/
    └── ai/
        ├── router.py
        ├── reliability.py
        ├── providers/
        │   └── common.py
        └── speech/
            ├── __init__.py
            ├── router.py
            ├── schemas.py
            ├── service.py
            ├── providers/
            │   ├── __init__.py
            │   ├── base.py
            │   └── openai.py
            └── tests/
                ├── test_service.py
                ├── test_router.py
                └── test_provider.py
```

### **Frontend**

```
frontend/src/
├── shared/
│   └── speech/
│       ├── api.ts
│       ├── types.ts
│       ├── useAudioRecorder.ts
│       ├── useTranscription.ts
│       ├── AudioWaveform.tsx
│       └── VoiceInputButton.tsx
├── features/
│   └── ai/
│       ├── AiStudioPage.tsx
│       └── workspace/
│           ├── AiChatWindow.tsx
│           ├── ChatComposer.tsx
│           ├── components.tsx
│           ├── reducer.ts
│           ├── streaming.ts
│           └── types.ts
└── index.css
```

This is the recommended target after consolidating the two existing speech implementations.

The generic speech functionality belongs in `shared/speech` because chat, RAG, forms and other independent features can reuse it without violating cross-feature import restrictions.

The chat-specific visual composition should remain in `features/ai/workspace`.

**Keep the existing chat design.** The necessary corrections concern functionality, architecture, security and lifecycle management rather than a visual redesign.

## **8. Libraries — what to keep, add and avoid**

| Technology                       | Decision                 |
| -------------------------------- | ------------------------ |
| WaveSurfer.js 7.12.12            | Keep                     |
| WaveSurfer Record plugin         | Keep                     |
| React                            | Keep                     |
| Base UI / shadcn                 | Keep                     |
| Lucide React                     | Keep                     |
| TanStack Query                   | Reuse where appropriate  |
| Zod                              | Keep                     |
| i18next                          | Integrate                |
| HTTPX                            | Keep                     |
| FastAPI                          | Keep                     |
| Pydantic                         | Keep                     |
| python-multipart                 | Keep                     |
| Redis                            | Reuse for quotas         |
| Prometheus / OpenTelemetry       | Reuse for speech metrics |
| FFmpeg / ffprobe                 | Add                      |
| OpenAI SDK                       | Not necessary            |
| Additional recording library     | Not necessary            |
| Additional state-machine library | Not necessary            |
| Faster Whisper                   | Optional future provider |
| New speech microservice          | Not necessary            |

I verified that the latest commit already includes:

```
"wavesurfer.js": "^7.12.12"
```

Therefore, you do not need to reinstall or introduce another recording library.

## **9. Implementation order**

## **Correction checklist**

0 / 25 completed

Phase 1 — Restore functionality

P0-01: Add missing STT settings

P0-02: Register speech router

P0-03: Move recording hook

P0-04: Fix API imports and type reexports

P0-05: Remove extracted package

P0-06: Integrate capability metadata

P0-07: Fix design violations

P0-08: Investigate potential secrets

Phase 2 — Production security and performance

BE-01/02: Validate decoded audio and duration

BE-03: Add speech usage quotas

BE-04/05: Reuse HTTP pooling and provider resilience

BE-06/07/08: Errors, metrics and cancellation

FE-01/02: Consolidate recording implementations

FE-03/04/05/06: Fix recording lifecycle and rendering

FE-07/08/09/10: Chat performance, error UX and translations

Phase 3 — CI and verification

CI-01: Format backend files

CI-02: Correct OpenAPI path and regenerate types

CI-03: Align Docker uv version

CI-04: Resolve platform configuration tests

Add endpoint and browser regression tests

Run full repository validation

Phase 4 — Optional chat extensions

Unify AI streaming protocols

Implement multi-turn chat

Implement conversation persistence

Connect authorized RAG attachments

&#x20;Copy correction checklist

## **10. Required verification after corrections**

One additional import that must be corrected as part of P0-04 is in:

```
frontend/src/features/speech/types.ts
```

Replace:

```
export type { TranscriptionResponse } from "@/api/speech";
```

With:

```
export type {
    TranscriptionResponse
} from "@/shared/speech/api";
```

Search for any remaining references to incorrect paths:

```
rg '@/api/speech|features/shared/speech' frontend/src
```

### **Backend tests**

```
cd backend

uv run ruff format .
uv run ruff check .
uv run pyright

uv run pytest modules/ai/speech/tests -v
uv run pytest tests/test_platform_config_service.py -v
```

### **Frontend tests**

```
cd frontend

npm ci
npm run format
npm run typecheck
npm run lint
npm run design:check

npm run test -- \
  src/features/ai/workspace/streamChat.test.ts

npm run api:generate:all
npm run api:check
npm run build
```

### **Full application validation**

From the repository root:

```
make check
make test
make security-audit
```

### **Speech-specific acceptance tests**

| Test scenario                              | Expected result                    |
| ------------------------------------------ | ---------------------------------- |
| STT disabled                               | Microphone hidden                  |
| AI module disabled                         | Speech unavailable                 |
| Microphone permission denied               | Actionable error                   |
| Microphone permission pending, then cancel | No microphone resource leak        |
| Record and stop                            | Transcription inserted             |
| Record and pause/resume                    | Correct audio and duration         |
| Discard recording                          | No transcription request           |
| Cancel transcription                       | No stale text insertion            |
| Navigate away while recording              | Microphone released                |
| Empty recording                            | Rejected                           |
| Invalid audio                              | Rejected before provider call      |
| Oversized recording                        | HTTP 413                           |
| Audio exceeding duration limit             | Rejected before provider call      |
| Unauthorized API request                   | HTTP 401/403                       |
| Missing provider configuration             | HTTP 503                           |
| Provider timeout                           | HTTP 504                           |
| Rapid repeated requests                    | Rate limiting enforced             |
| Multiple concurrent users                  | No resource or data leakage        |
| Chrome, Firefox and Safari                 | Recording and transcription work   |
| Dark and light themes                      | Correct waveform and controls      |
| Voice input with existing typed text       | No text loss                       |
| Turkish, English and Dutch recordings      | Correct multilingual transcription |

