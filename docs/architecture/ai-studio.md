# AI Studio composition and global assistant

## Decision

AI Studio is a **composition and navigation layer** under `/ai/*`. It does not own RAG, memory, agent, MCP or model logic. Those remain in their existing feature modules:

- `src/features/rag` — knowledge, indexing, retrieval, evaluation
- `src/features/memory` — memory list/detail/audit and forget workflow
- `src/features/agents` — agent configuration, runs, traces and output
- `src/features/integrations/mcp` — MCP servers, connections and tool consent
- `src/features/ai/models` — provider/model inspection and connectivity testing
- `src/features/ai/conversations` — local conversation resume surface
- `src/features/ai/usage` — run token/cost/latency reporting

`src/features/ai/studio` owns only the shared tabs, route definitions and the `Outlet` layout.

## Routes

| Route | Content |
| --- | --- |
| `/ai` | Overview |
| `/ai/models` | Models |
| `/ai/rag` | Knowledge & RAG |
| `/ai/memory` | Memory |
| `/ai/agents` | Agents |
| `/ai/mcp` | MCP |
| `/ai/conversations` | Conversations |
| `/ai/usage` | Usage |

Legacy `/rag`, `/memory` and `/agent` redirect to their nested AI Studio routes with `replace`, preserving browser history and deep links. Each nested route keeps its own capability/feature gate, so direct navigation to a disabled feature renders the existing unavailable state instead of leaking content.

The sidebar exposes one `ai-studio` item with `matchPrefixes: ["/ai"]`; it no longer renders Playground, Knowledge, Memory or Agent children. Active state therefore covers `/ai` and every nested AI route.

## Conversation state

`AiConversationsProvider` (`src/features/ai/workspace/conversationStore.tsx`) is the single authoritative owner of browser-saved conversations and drafts. `AiChatWindow` and the AI Studio Conversations page both consume it.

- Streaming and pending requests remain local to the mounted `AiChatWindow`.
- The assistant host lives in `AppLayout`, so navigating routes does not unmount the conversation or interrupt streaming.
- AI Studio resumes a conversation by setting a request in `AiAssistantContext`; the host opens the assistant and the chat switches to the requested conversation.
- There is exactly one chat surface. AI Studio never embeds a second chat instance.

## Assistant modes

The assistant has **no semantic or retrieval mode selector**. Text and speech
submit the same canonical command; the backend selects chat, retrieval, native
tools or MCP tools automatically. `AiAssistantContext` owns one presentation
mode only: `collapsed`, `floating`, `docked` or `fullscreen`. `AiAssistantHost`
owns safe-area positioning, viewport constraints and responsive fallbacks;
`AiChatWindow` owns header controls and content layout. Floating/docked/fullscreen
geometry never modifies conversation state.

Pending approvals from the assistant are rendered from the server-issued
approval record; approving or declining resumes the persisted run through the
AI approval endpoint.

## Verification

- Unit tests cover tab visibility by capability/feature, nested active-state matching, legacy redirects, conversation summaries/storage validation, assistant mode switching and the removal of the embedded AI Studio chat.
- `npm run design:check`, `npm run typecheck`, `npm test`, `npm run lint` and `npm run build` are the required gates for changes in this area.
