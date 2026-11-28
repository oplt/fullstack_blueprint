import { z } from "zod";
import { apiFetch } from "@/lib/api";

const transcriptionSchema = z.object({
    text: z.string(),
    provider: z.string(),
    model: z.string(),
});

export type TranscriptionResponse = z.infer<typeof transcriptionSchema>;

export async function transcribeAudio(audio: Blob, signal?: AbortSignal): Promise<TranscriptionResponse> {
    const mime = audio.type.split(";")[0];
    const extension = mime.includes("mp4") ? "m4a" : mime.includes("ogg") ? "ogg" : "webm";
    const body = new FormData();
    body.append("file", audio, `recording.${extension}`);
    const result = await apiFetch<unknown>("/ai/audio/transcriptions", { method: "POST", body, signal }, false);
    return transcriptionSchema.parse(result);
}
