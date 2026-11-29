import { z } from "zod";
import { ApiError, apiFetch } from "@/lib/api";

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

export function isAbortError(error: unknown): boolean {
    return typeof error === "object" && error !== null && "name" in error && error.name === "AbortError";
}

/**
 * Only transient failures should offer a retry. Invalid format, oversized or
 * unprocessable recordings require recording again instead.
 */
export function isRetryableTranscriptionError(error: unknown): boolean {
    if (error instanceof ApiError) {
        return error.status === 429 || error.status >= 500;
    }
    return !isAbortError(error);
}

type Translate = (key: string, options?: { defaultValue?: string }) => string;

const STATUS_MESSAGES: Record<number, { key: string; fallback: string }> = {
    401: { key: "speech.errors.sessionExpired", fallback: "Your session expired. Sign in again." },
    403: { key: "speech.errors.forbidden", fallback: "Voice input is not available for your account." },
    404: { key: "speech.errors.disabled", fallback: "Speech transcription is disabled." },
    413: { key: "speech.errors.tooLarge", fallback: "Recording exceeds the maximum size." },
    415: { key: "speech.errors.unsupported", fallback: "Unsupported recording format." },
    422: { key: "speech.errors.unprocessable", fallback: "Recording could not be processed." },
    429: { key: "speech.errors.rateLimited", fallback: "Transcription limit reached." },
    503: { key: "speech.errors.unavailable", fallback: "Speech service temporarily unavailable." },
    504: { key: "speech.errors.timeout", fallback: "Transcription timed out." },
};

/**
 * Map structured API failures to actionable, localized messages. The backend
 * never exposes raw provider text, so this only keys off the HTTP status.
 */
export function transcriptionErrorMessage(error: unknown, t?: Translate): string {
    const message = (key: string, fallback: string) => (t ? t(key, { defaultValue: fallback }) : fallback);
    if (!(error instanceof ApiError)) {
        return message("speech.errors.generic", "Could not transcribe the recording. Please try again.");
    }
    const entry = STATUS_MESSAGES[error.status];
    if (!entry) {
        return message("speech.errors.generic", "Could not transcribe the recording. Please try again.");
    }
    return message(entry.key, entry.fallback);
}
