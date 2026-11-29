import { z } from "zod";
import { apiFetchStream } from "@/lib/api";
import { readSseFrames } from "./streaming";

const MAX_PROMPT_LENGTH = 32_000;
const MAX_HISTORY_MESSAGES = 20;
const MAX_HISTORY_LENGTH = 16_000;

const envelope = z.object({ type: z.string(), run_id: z.string(), sequence: z.number().int().nonnegative() });
const delta = envelope.extend({ delta: z.string() });
const completed = envelope.extend({ response: z.object({ output_text: z.string() }) });

/** Real IDs supplied by a persistent speech service; never manufacture IDs from text. */
type VoiceSource = Readonly<{ recordingId: string; transcriptId: string }>;
export type ChatContextMessage = Readonly<{
    role: "user" | "assistant";
    content: string;
    voiceSource?: VoiceSource;
}>;
export type ChatContext = Readonly<{
    history?: readonly ChatContextMessage[];
    voiceSource?: VoiceSource;
    voiceSources?: readonly VoiceSource[];
    conversationId?: string | null;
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
    return selected.map((message) => ({
        role: message.role,
        content: message.content,
        ...(message.voiceSource ? { voice_source: wire(message.voiceSource) } : {}),
    }));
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
): Promise<{ content: string; conversationId: string | null }> {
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
            }),
            signal,
        },
        false,
    );
    const conversationId = response.headers.get("x-ai-conversation-id");
    let text = "";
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
            case "text.delta":
                text += delta.parse(payload).delta;
                onText(text);
                break;
            case "run.completed": {
                const finalText = completed.parse(payload).response.output_text || text;
                signal.throwIfAborted();
                onText(finalText);
                return { content: finalText, conversationId };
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
