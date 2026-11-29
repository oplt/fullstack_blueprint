import { z } from "zod";
import { apiFetchStream } from "@/lib/api";
import { readSseFrames } from "./streaming";

const envelope = z.object({ type: z.string(), run_id: z.string(), sequence: z.number().int().nonnegative() });
const delta = envelope.extend({ delta: z.string() });
const completed = envelope.extend({ response: z.object({ output_text: z.string() }) });

/** Adapter for the actual backend protocol (dotted events, snake_case fields). */
export async function streamChat(prompt: string, onText: (text: string) => void, signal: AbortSignal) {
    const response = await apiFetchStream(
        "/ai/stream",
        {
            method: "POST",
            headers: { Accept: "text/event-stream" },
            body: JSON.stringify({ user_prompt: prompt, response_format: "text", tools: [] }),
            signal,
        },
        false,
    );
    let text = "";
    let lastSequence = -1;
    let runId: string | undefined;
    for await (const frame of readSseFrames(response, signal)) {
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
                onText(finalText);
                return finalText;
            }
            case "run.failed":
            case "run.cancelled":
                throw new Error("AI generation did not complete.");
            default:
                break;
        }
    }
    throw new Error("AI stream ended before completion.");
}
