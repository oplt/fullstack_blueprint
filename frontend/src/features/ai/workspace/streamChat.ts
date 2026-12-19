import { fitsPrompt } from "./promptLength";
import { z } from "zod";
import { apiFetch, apiFetchStream } from "@/lib/api";
import { readSseFrames } from "./streaming";
import type { AssistantPageContext } from "./AiAssistantContext.tsx";
import { aiCitationSchema } from "./types";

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
const approvalEvent = envelope.extend({
    approval_id: z.string().min(1),
    reason: z.string().optional(),
    tool_identifier: z.string().optional(),
    parameters: z.record(z.string(), z.unknown()).optional(),
});

const failedEvent = envelope.extend({
    error_type: z.string().min(1),
    message: z.string().min(1),
    error_reason: z.string().optional(),
});

/** Error surfaced from a failed assistant stream event; never a raw remote detail. */
export class AssistantStreamError extends Error {
    readonly errorType: string;
    readonly errorReason: string | undefined;
    constructor(errorType: string, errorReason: string | undefined, message: string) {
        super(message);
        this.name = "AssistantStreamError";
        this.errorType = errorType;
        this.errorReason = errorReason;
    }
}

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
    mcpConnectionId?: string;
    /** Stable ID for one user intent, reused across reconnect/status retries. */
    requestId?: string;
}>;

/**
 * Canonical assistant command. Text and speech submit the same shape; the
 * backend decides which capabilities (chat, documents, tools, MCP) to use.
 */
export type AssistantCommand = Readonly<{
    requestId: string;
    conversationId?: string | null;
    input: Readonly<{
        text: string;
        source: "text" | "voice";
        transcriptId?: string;
        recordingId?: string;
    }>;
    context?: Readonly<{
        module?: string;
        route?: string;
        projectId?: string;
        taskId?: string;
        attachmentIds?: readonly string[];
        recordingId?: string;
        transcriptId?: string;
        contextEnabled?: boolean;
    }>;
    preferences?: Readonly<{
        locale?: string;
        timezone?: string;
        responseFormat?: "text" | "voice";
    }>;
}>;

export function buildAssistantCommand(
    prompt: string,
    context: ChatContext = {},
    requestId: string = crypto.randomUUID(),
): AssistantCommand {
    const voiceSource = context.voiceSource ?? context.voiceSources?.[0];
    const page = context.pageContext;
    return {
        requestId,
        ...(context.conversationId ? { conversationId: context.conversationId } : {}),
        input: {
            text: prompt.trim(),
            source: voiceSource ? "voice" : "text",
            ...(voiceSource ? { recordingId: voiceSource.recordingId, transcriptId: voiceSource.transcriptId } : {}),
        },
        ...(page
            ? {
                  context: {
                      module: page.module,
                      route: page.route,
                      projectId: page.projectId,
                      taskId: page.taskId,
                      attachmentIds: page.documentIds,
                      recordingId: page.recordingId,
                      transcriptId: page.transcriptId,
                      contextEnabled: page.includePageContext,
                  },
              }
            : {}),
    };
}

type RetrievalFlags = Readonly<{
    retrievalDegraded: boolean;
    noMatches: boolean;
    memoryDegraded: boolean;
}>;

type PendingApproval = Readonly<{
    runId: string;
    approvalId: string;
    reason?: string;
    toolIdentifier?: string;
    parameters?: Record<string, unknown>;
}>;

export type AssistantToolProgress = Readonly<{
    id: string;
    toolIdentifier: string;
    status: "running" | "pending_approval" | "completed" | "failed";
    message?: string;
}>;

const progressEvent = envelope.extend({
    tool_identifier: z.string().optional(),
    tool_call_id: z.string().optional(),
    attempt: z.number().int().optional(),
    message: z.string().optional(),
});

export type ChatResult = Readonly<{
    content: string;
    conversationId: string | null;
    citations: ChatCitation[];
    retrieval: RetrievalFlags;
    runId?: string;
    approval?: PendingApproval;
}>;

type ChatCitation = Readonly<{
    id: string;
    title: string;
    snippet?: string;
    sourceType?: string;
    documentId?: string;
    recordingId?: string;
    pageNumber?: number | null;
    indexRevisionId?: string | null;
    transcriptId?: string;
    transcriptVersion?: number;
    segmentId?: string;
    startMs?: number;
    endMs?: number;
}>;

function wire(source?: VoiceSource) {
    return source ? { recording_id: source.recordingId, transcript_id: source.transcriptId } : undefined;
}

export async function getAssistantTurnStatus(
    requestId: string,
    signal?: AbortSignal,
): Promise<{
    client_request_id: string;
    status: string;
    run_id: string | null;
    conversation_id: string | null;
    error_code: string | null;
}> {
    const params = new URLSearchParams({ client_request_id: requestId });
    return apiFetch(`/ai/turns/status?${params.toString()}`, { method: "GET", signal });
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
    onProgress?: (progress: AssistantToolProgress) => void,
): Promise<ChatResult> {
    signal.throwIfAborted();
    const input = prompt.trim();
    if (!input || !fitsPrompt(input)) {
        throw new Error("Invalid AI prompt length.");
    }
    const command = buildAssistantCommand(prompt, context, context?.requestId);
    const response = await apiFetchStream(
        "/ai/stream",
        {
            method: "POST",
            headers: { Accept: "text/event-stream" },
            body: JSON.stringify({
                user_prompt: command.input.text,
                source: command.input.source,
                response_format: "text",
                tools: [],
                client_request_id: command.requestId,
                ...(command.conversationId ? { conversation_id: command.conversationId } : {}),
                history: buildHistory(context?.history),
                ...(context?.mcpConnectionId ? { mcp_connection_id: context.mcpConnectionId } : {}),
                ...(context?.voiceSource ? { voice_source: wire(context.voiceSource) } : {}),
                ...(context?.voiceSources?.length
                    ? { voice_sources: context.voiceSources.map((source) => wire(source)) }
                    : {}),
                ...(command.context
                    ? {
                          page_context: {
                              module: command.context.module,
                              route: command.context.route,
                              project_id: command.context.projectId,
                              task_id: command.context.taskId,
                              document_ids: command.context.attachmentIds ?? [],
                              recording_id: command.context.recordingId,
                              transcript_id: command.context.transcriptId,
                              include_page_context: command.context.contextEnabled ?? true,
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
    let approval: PendingApproval | undefined;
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
                        transcriptId: source.transcriptId,
                        transcriptVersion: source.transcriptVersion,
                        segmentId: source.segmentId,
                        startMs: source.startMs,
                        endMs: source.endMs,
                    }));
                    retrieval = {
                        retrievalDegraded: parsed.retrieval_degraded ?? false,
                        noMatches: parsed.no_matches ?? false,
                        memoryDegraded: parsed.memory_degraded ?? false,
                    };
                }
                break;
            case "approval.required":
                {
                    const parsed = approvalEvent.parse(payload);
                    approval = {
                        runId: event.run_id,
                        approvalId: parsed.approval_id,
                        reason: parsed.reason,
                        toolIdentifier: parsed.tool_identifier,
                        parameters: parsed.parameters,
                    };
                }
                break;
            case "tool.started":
            case "tool.pending_approval":
            case "tool.completed":
            case "tool.failed":
                {
                    const parsed = progressEvent.parse(payload);
                    const identifier = parsed.tool_identifier?.trim();
                    if (identifier) {
                        onProgress?.({
                            id: [
                                parsed.run_id,
                                String(parsed.sequence),
                                parsed.tool_call_id ?? identifier,
                                String(parsed.attempt ?? 0),
                            ].join(":"),
                            toolIdentifier: identifier,
                            status:
                                parsed.type === "tool.started"
                                    ? "running"
                                    : parsed.type === "tool.pending_approval"
                                      ? "pending_approval"
                                      : parsed.type === "tool.completed"
                                        ? "completed"
                                        : "failed",
                            message: parsed.message,
                        });
                    }
                }
                break;
            case "external.degraded":
                {
                    const parsed = progressEvent.parse(payload);
                    onProgress?.({
                        id: "external.degraded",
                        toolIdentifier: "External tools",
                        status: "failed",
                        message: parsed.message ?? "External tools unavailable.",
                    });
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
                return {
                    content: finalText,
                    conversationId,
                    citations,
                    retrieval,
                    runId,
                    ...(approval ? { approval } : {}),
                };
            }
            case "run.failed": {
                const failure = failedEvent.parse(payload);
                throw new AssistantStreamError(failure.error_type, failure.error_reason, failure.message);
            }
            case "run.cancelled":
                throw new Error("AI generation cancelled.");
            default:
                break;
        }
    }
    signal.throwIfAborted();
    throw new Error("AI stream ended before completion.");
}
