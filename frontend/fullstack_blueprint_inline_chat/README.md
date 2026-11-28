# Inline AI chat + voice composer

Target: `oplt/fullstack_blueprint`, main tree 0410ffbcfe5974a45c9d6b846c260e21d6d0393d.

## Install

1. Install the backend speech module from `fullstack_blueprint_speech.zip` and follow its integration guide. The current remote tree does not contain that module. Enable AI and STT, configure the OpenAI key, and enable the AI platform capability. The expected speech endpoint is `POST /api/v1/ai/audio/transcriptions` with multipart `file` and JSON `{text,provider,model}`.
2. Copy the `frontend/` directory from this archive into your repository (merge directories, do not delete existing files). `frontend/src/api/speech.ts` is the same adapter as the previous package. Existing dialog-based speech components can remain; the new shared hook is independent of them. If both are retained, consolidate their recording logic into one shared hook later rather than maintaining two versions.
3. From the repository root run `python /path/to/apply_chat_integration.py /path/to/chat-design.css.append`. The script checks anchors before editing. It inserts the chat above metrics on the existing `/ai` page, exports the existing raw SSE parser, appends the scoped CSS to `index.css`, and documents the design in `DESIGN.md`. Inspect `git diff`. If the repository has changed since the target commit, resolve any anchor conflict manually.
4. Set `VITE_STT_ENABLED=true` in `frontend/.env` (or expose `speech` in platform metadata and use that instead). This public UI flag is not an authorization mechanism. Backend deployment flag and authentication remain mandatory. For production prefer authoritative platform metadata and remove the env fallback.
5. `cd frontend && npm install wavesurfer.js@^7` (skip if installed), then `npm run format`, `npm run typecheck`, `npm run lint`, `npm run design:check`, `npm run test -- src/features/ai/workspace/streamChat.test.ts`, `npm run build`.

## Behavior and scope

- Existing AI Studio route and all its prompt/evaluation panels are preserved. No new router entries.
- The existing `ConversationHistory` and `MarkdownRenderer`, Button and Textarea are reused. The new recorder calls WaveSurfer Record plugin and central cookie/CSRF-aware API client; no separate UI framework or CSS import.
- The inline recorder is shown in place of the textarea. Stop uploads audio, transcription appends to the draft; only Send invokes the AI stream. Pause, resume, discard and 60-second wall-clock limit are supported. The microphone remains live while paused; cancel stops it. The user is informed audio is sent when stopped. Audio is never intentionally persisted in the browser. The browser-side cap is not a server duration limit.
- Existing `/ai/stream` accepts one `user_prompt`, not a typed message history or document IDs. This implementation displays local conversation history but explicitly makes independent requests. The paperclip explains the limitation; no fake upload or automatic RAG context. To support actual multi-turn chat, extend the backend request contract with bounded role-validated history and enforce server-side permissions/quotas. Do not inject conversation history into system prompts.
- Backend streaming emits `text.delta`, `run.completed`, `run.failed` with snake_case fields, whereas existing workspace parser expects underscore event types and camelCase fields. The new `streamChat.ts` adapts the wire protocol by reusing the raw SSE reader. Existing workspace types/reducer and stories remain unchanged; later unify the two event protocols.
- Existing backend runs are persisted as defined by the stream endpoint. Frontend history is local to the mounted page, not a saved conversation. No tools are passed. Default provider configuration is reused.
- UI-specific teal and dark surface tokens intentionally override only the chat scope, not the global Geist-style primary. Actual rendering depends on existing fonts, density and browser; screenshot parity has not been measured.
- Full browser microphone, permission-denial, cancel-during-permission, pause/resume, network failure, auth/logout, actual provider, theme and accessibility tests are required before production. Run the repo checks above. The previous speech module also needs server-side decoded duration/format verification and provider cost controls.
