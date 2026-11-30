import { z } from "zod";
import { apiFetchStream } from "@/lib/api";
import { readSseFrames } from "./streaming";
import type { AssistantPageContext } from "./AiAssistantContext.tsx";
import { aiCitationSchema } from "./types";

const MAX_PROMPT_LENGTH = 32_000;
const MAX_HISTORY_MESSAGES = 20;
const MAX_HISTORY_LENGTH = 16_000;

const envelope = z.object({ type: z.string(), run_id: z.string(), sequence: z.number().int().nonnegative() });
const delta = envelope.extend({ delta: z.string() });
const completed = envelope.extend({ response: z.object({ output_text: z.string() }) });
const sourcesEvent = envelope.extend({
    retrieval_degraded: z.boolean().optional(),
    no_matches: z.boolean().optional(),
    memory_degraded: z.boolean().optional(),
    sources: z.array(aiCitationSchema),
});

/** Real IDs supplied by a persistent speech service; never manufacture IDs from text. */
type VoiceSource = Readonly<{ recordingId: string; transcriptId: string }>;
export type ChatContextMessage = Readonly<{
    role: "user" | "assistant";
    content: string;
    voiceSource?: VoiceSource;
    voiceSources?: readonly VoiceSource[];
}>;
export type ChatContext = Readonly<{
    history?: readonly ChatContextMessage[];
    voiceSource?: VoiceSource;
    voiceSources?: readonly VoiceSource[];
    conversationId?: string | null;
    pageContext?: AssistantPageContext;
    retrievalMode?: "auto" | "required" | "disabled";
    intentMode?: "auto" | "chat" | "documents" | "notes" | "actions" | "meeting";
    mcpConnectionId?: string | null;
}>;

export type RetrievalFlags = Readonly<{
    retrievalDegraded: boolean;
    noMatches: boolean;
    memoryDegraded: boolean;
}>;

export type ChatCitation = Readonly<{
    id: string;
    title: string;
    snippet?: string;
    sourceType?: string;
    documentId?: string;
    recordingId?: string;
    pageNumber?: number | null;
    indexRevisionId?: string | null;
}>;

function wire(source?: VoiceSource) {
    return source ? { recording_id: source.recordingId, transcript_id: source.transcriptId } : undefined;
}

/** Bound history by newest messages and total characters. */
function buildHistory(history: readonly ChatContextMessage[] = []) {
    const selected: ChatContextMessage[] = [];
    let total = 0;
    for (const message of history.slice(-MAX_HISTORY_MESSAGES).reverse()) {
        if (!message.content.trim()) continue;
        if (total + message.content.length > MAX_HISTORY_LENGTH) break;
        selected.push(message);
        total += message.content.length;
    }
    selected.reverse();
    return selected.map((message) => {
        const sources = message.voiceSources?.length
            ? [...message.voiceSources]
            : message.voiceSource
              ? [message.voiceSource]
              : [];
        return {
            role: message.role,
            content: message.content,
            ...(sources.length ? { voice_sources: sources.map((source) => wire(source)) } : {}),
        };
    });
}

/**
 * Adapter for AiStreamRequest. History is sent as structured data, never encoded
 * inside user_prompt. Conversation identity comes from the server response header
 * so reloaded chats can continue the same server-side conversation.
 */
// eslint-disable-next-line complexity
export async function streamChat(
    prompt: string,
    onText: (text: string) => void,
    signal: AbortSignal,
    context?: ChatContext,
): Promise<{
    content: string;
    conversationId: string | null;
    citations: ChatCitation[];
    retrieval: RetrievalFlags;
}> {
    signal.throwIfAborted();
    if (!prompt.trim() || prompt.length > MAX_PROMPT_LENGTH) {
        throw new Error("Invalid AI prompt length.");
    }
    const response = await apiFetchStream(
        "/ai/stream",
        {
            method: "POST",
            headers: { Accept: "text/event-stream" },
            body: JSON.stringify({
                user_prompt: prompt,
                response_format: "text",
                tools: [],
                ...(context?.conversationId ? { conversation_id: context.conversationId } : {}),
                history: buildHistory(context?.history),
                ...(context?.voiceSource ? { voice_source: wire(context.voiceSource) } : {}),
                ...(context?.voiceSources?.length
                    ? { voice_sources: context.voiceSources.map((source) => wire(source)) }
                    : {}),
                retrieval_mode: context?.retrievalMode ?? "auto",
                intent_mode: context?.intentMode ?? "auto",
                assistant_mode: context?.mcpConnectionId ? "mcp" : "native",
                ...(context?.mcpConnectionId ? { mcp_connection_id: context.mcpConnectionId } : {}),
                ...(context?.pageContext
                    ? {
                          page_context: {
                              module: context.pageContext.module,
                              route: context.pageContext.route,
                              project_id: context.pageContext.projectId,
                              task_id: context.pageContext.taskId,
                              document_ids: context.pageContext.documentIds ?? [],
                              recording_id: context.pageContext.recordingId,
                              transcript_id: context.pageContext.transcriptId,
                              include_page_context: context.pageContext.includePageContext,
                          },
                      }
                    : {}),
            }),
            signal,
        },
        false,
    );
    const conversationId = response.headers.get("x-ai-conversation-id");
    let text = "";
    let citations: ChatCitation[] = [];
    let retrieval: RetrievalFlags = {
        retrievalDegraded: false,
        noMatches: false,
        memoryDegraded: false,
    };
    let lastSequence = -1;
    let runId: string | undefined;
    for await (const frame of readSseFrames(response, signal)) {
        signal.throwIfAborted();
        const payload: unknown = JSON.parse(frame.data);
        const event = envelope.parse(payload);
        if (runId && event.run_id !== runId) throw new Error("Unexpected AI run ID.");
        runId = event.run_id;
        if (event.sequence <= lastSequence) continue;
        lastSequence = event.sequence;
        switch (event.type) {
            case "sources":
                {
                    const parsed = sourcesEvent.parse(payload);
                    citations = parsed.sources.map((source) => ({
                        id: source.id,
                        title: source.title,
                        snippet: source.snippet,
                        sourceType: source.sourceType,
                        documentId: source.documentId,
                        recordingId: source.recordingId,
                        pageNumber: source.pageNumber ?? undefined,
                        indexRevisionId: source.indexRevisionId ?? undefined,
                    }));
                    retrieval = {
                        retrievalDegraded: parsed.retrieval_degraded ?? false,
                        noMatches: parsed.no_matches ?? false,
                        memoryDegraded: parsed.memory_degraded ?? false,
                    };
                }
                break;
            case "text.delta":
                text += delta.parse(payload).delta;
                onText(text);
                break;
            case "run.completed": {
                const finalText = completed.parse(payload).response.output_text || text;
                signal.throwIfAborted();
                onText(finalText);
                return { content: finalText, conversationId, citations, retrieval };
            }
            case "run.failed":
            case "run.cancelled":
                throw new Error("AI generation did not complete.");
            default:
                break;
        }
    }
    signal.throwIfAborted();
    throw new Error("AI stream ended before completion.");
}
