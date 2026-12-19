import { z } from "zod";
import { ApiError, apiFetch } from "@/lib/api";

// Optional metadata keeps the existing text/provider/model response compatible
// while allowing the backend to introduce persistent, timestamped transcripts.
const segmentSchema = z
    .object({
        id: z.string().min(1).optional(),
        start_ms: z.number().int().nonnegative(),
        end_ms: z.number().int().nonnegative(),
        text: z.string(),
        speaker_id: z.string().nullable().optional(),
    })
    .refine((segment) => segment.end_ms >= segment.start_ms, {
        message: "Segment end must not precede its start",
        path: ["end_ms"],
    });

const transcriptionSchema = z.object({
    text: z.string(),
    provider: z.string(),
    model: z.string(),
    recording_id: z.string().min(1).nullable().optional(),
    transcript_id: z.string().min(1).nullable().optional(),
    language: z.string().nullable().optional(),
    duration_ms: z.number().int().nonnegative().nullable().optional(),
    segments: z.array(segmentSchema).optional(),
    // This endpoint returns completed transcripts, not streaming partials.
    status: z.literal("final").optional(),
});

export type TranscriptionResponse = z.infer<typeof transcriptionSchema>;

// eslint-disable-next-line complexity
function audioExtension(mimeType: string): string {
    const mime = mimeType.split(";", 1)[0].trim().toLowerCase();
    switch (mime) {
        case "audio/mp4":
        case "video/mp4":
        case "audio/m4a":
        case "audio/x-m4a":
            return "m4a";
        case "audio/ogg":
        case "application/ogg":
            return "ogg";
        case "audio/wav":
        case "audio/wave":
        case "audio/x-wav":
        case "audio/vnd.wave":
            return "wav";
        case "audio/webm":
        case "video/webm":
            return "webm";
        default:
            // The backend inspects the actual bytes, not the filename or MIME.
            return "bin";
    }
}

export type TranscriptionRequestOptions = {
    mode?: "dictation" | "chat" | "note" | "meeting";
    persistAudio?: boolean;
    persistTranscript?: boolean;
    processingPolicy?: "local_only" | "hybrid" | "cloud_allowed";
    idempotencyKey?: string;
};

// eslint-disable-next-line complexity
export async function transcribeAudio(
    audio: Blob,
    signal?: AbortSignal,
    options?: TranscriptionRequestOptions,
): Promise<TranscriptionResponse> {
    signal?.throwIfAborted();
    if (!audio.size) {
        throw new ApiError({ status: 422, detail: "Recording is empty", fieldErrors: {} });
    }

    const body = new FormData();
    body.append("file", audio, `recording.${audioExtension(audio.type)}`);
    if (options?.mode) body.append("mode", options.mode);
    if (options?.persistAudio !== undefined) {
        body.append("persist_audio", String(options.persistAudio));
    }
    if (options?.persistTranscript !== undefined) {
        body.append("persist_transcript", String(options.persistTranscript));
    }
    if (options?.processingPolicy) {
        body.append("processing_policy", options.processingPolicy);
    }
    // Keep authentication/CSRF handling in apiFetch; do not set multipart
    // Content-Type manually or automatically replay a potentially billable POST.
    const result = await apiFetch<unknown>(
        "/speech/transcriptions",
        {
            method: "POST",
            body,
            signal,
            ...(options?.idempotencyKey ? { headers: { "Idempotency-Key": options.idempotencyKey } } : {}),
        },
        false,
    );
    signal?.throwIfAborted();
    return transcriptionSchema.parse(result);
}

export function isAbortError(error: unknown): boolean {
    return typeof error === "object" && error !== null && "name" in error && error.name === "AbortError";
}

/** Offer manual retry only for transient errors, not invalid API contracts. */
export function isRetryableTranscriptionError(error: unknown): boolean {
    if (isAbortError(error) || error instanceof z.ZodError || error instanceof SyntaxError) return false;
    if (error instanceof Error && error.name === "TranscriptionTimeoutError") return true;
    if (error instanceof ApiError) {
        return error.status === 408 || error.status === 429 || (error.status >= 500 && error.status <= 599);
    }
    // Browser fetch reports most network failures as TypeError.
    return error instanceof TypeError;
}

type Translate = (key: string, options?: { defaultValue?: string }) => string;

const STATUS_MESSAGES: Record<number, { key: string; fallback: string }> = {
    401: { key: "speech.errors.sessionExpired", fallback: "Your session expired. Sign in again." },
    403: { key: "speech.errors.forbidden", fallback: "Voice input is not available for your account." },
    404: { key: "speech.errors.disabled", fallback: "Speech transcription is disabled." },
    408: { key: "speech.errors.timeout", fallback: "Transcription timed out." },
    413: { key: "speech.errors.tooLarge", fallback: "Recording exceeds the maximum size." },
    415: { key: "speech.errors.unsupported", fallback: "Unsupported recording format." },
    422: { key: "speech.errors.unprocessable", fallback: "Recording could not be processed." },
    429: { key: "speech.errors.rateLimited", fallback: "Transcription limit reached." },
    499: { key: "speech.errors.cancelled", fallback: "Transcription was cancelled." },
    503: { key: "speech.errors.unavailable", fallback: "Speech service temporarily unavailable." },
    504: { key: "speech.errors.timeout", fallback: "Transcription timed out." },
};

/** Map failures to localized messages without exposing raw provider output. */
export function transcriptionErrorMessage(error: unknown, t?: Translate): string {
    const message = (key: string, fallback: string) => (t ? t(key, { defaultValue: fallback }) : fallback);
    if (error instanceof z.ZodError || error instanceof SyntaxError) {
        return message("speech.errors.invalidResponse", "The transcription service returned an invalid response.");
    }
    if (isAbortError(error)) {
        return message("speech.errors.cancelled", "Transcription was cancelled.");
    }
    const entry = error instanceof ApiError ? STATUS_MESSAGES[error.status] : undefined;
    return entry
        ? message(entry.key, entry.fallback)
        : message("speech.errors.generic", "Could not transcribe the recording. Please try again.");
}
