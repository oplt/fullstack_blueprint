import { useCallback, useEffect, useRef, useState } from "react";
import { isAbortError, isRetryableTranscriptionError, transcribeAudio } from "./api";
import type { TranscriptionRequestOptions } from "./api";
import type { TranscriptionResponse } from "./api";

export type TranscriptionJob = {
    /** Client-generated identifier, not a server job ID. */
    id: string;
    attempt: number;
    status: "running" | "succeeded" | "failed" | "cancelled";
    startedAt: number;
    finishedAt: number | null;
    result: TranscriptionResponse | null;
    error: unknown;
    canRetry: boolean;
};

type Options = {
    timeoutMs?: number;
};

type Request = {
    controller: AbortController;
    job: TranscriptionJob;
};

const DEFAULT_TIMEOUT_MS = 180_000;

class TranscriptionTimeoutError extends Error {
    constructor() {
        super("Transcription timed out.");
        this.name = "TranscriptionTimeoutError";
    }
}

function cancelled() {
    return new DOMException("Transcription cancelled", "AbortError");
}

/**
 * One in-flight transcription per hook. The current API is synchronous HTTP,
 * so job status is client-side only. Explicit retries avoid duplicate provider
 * charges and quota consumption caused by automatic retries.
 */
export function useTranscription({ timeoutMs = DEFAULT_TIMEOUT_MS }: Options = {}) {
    const [job, setJob] = useState<TranscriptionJob | null>(null);
    const active = useRef<Request | null>(null);
    const lastJob = useRef<TranscriptionJob | null>(null);
    const retryAudio = useRef<Blob | null>(null);
    const retryOptions = useRef<TranscriptionRequestOptions | undefined>(undefined);
    const mounted = useRef(true);

    const publish = useCallback((next: TranscriptionJob | null) => {
        lastJob.current = next;
        if (mounted.current) setJob(next);
    }, []);

    useEffect(() => {
        mounted.current = true;
        return () => {
            mounted.current = false;
            const request = active.current;
            active.current = null;
            request?.controller.abort(cancelled());
            retryAudio.current = null;
            retryOptions.current = undefined;
            lastJob.current = null;
        };
    }, []);

    const cancel = useCallback(() => {
        const request = active.current;
        active.current = null;
        request?.controller.abort(cancelled());
        retryAudio.current = null;
        retryOptions.current = undefined;
        const previous = lastJob.current;
        if (previous && (previous.status === "running" || previous.status === "failed")) {
            publish({
                ...previous,
                status: "cancelled",
                finishedAt: Date.now(),
                error: null,
                canRetry: false,
            });
        }
    }, [publish]);

    const transcribe = useCallback(
        // eslint-disable-next-line complexity
        async (audio: Blob, options?: TranscriptionRequestOptions): Promise<TranscriptionResponse> => {
            if (!mounted.current) throw cancelled();
            if (audio.size === 0) throw new Error("Recording is empty.");

            const previous = lastJob.current;
            const isRetry = previous?.status === "failed" && previous.canRetry && retryAudio.current === audio;
            // Invalidate an older request before aborting it. Its settlement must
            // never overwrite the state of a newer request.
            const superseded = active.current;
            active.current = null;
            superseded?.controller.abort(cancelled());
            const controller = new AbortController();
            const request: Request = {
                controller,
                job: {
                    id: isRetry && previous ? previous.id : crypto.randomUUID(),
                    attempt: isRetry && previous ? previous.attempt + 1 : 1,
                    status: "running",
                    startedAt: Date.now(),
                    finishedAt: null,
                    result: null,
                    error: null,
                    canRetry: false,
                },
            };
            active.current = request;
            retryAudio.current = audio;
            retryOptions.current = options;
            publish(request.job);

            const effectiveTimeout = Number.isFinite(timeoutMs) && timeoutMs > 0 ? timeoutMs : DEFAULT_TIMEOUT_MS;
            const timer = setTimeout(() => controller.abort(new TranscriptionTimeoutError()), effectiveTimeout);
            try {
                const result = await transcribeAudio(audio, controller.signal, options);
                controller.signal.throwIfAborted();
                if (active.current !== request || !mounted.current) throw cancelled();
                retryAudio.current = null;
                publish({ ...request.job, status: "succeeded", finishedAt: Date.now(), result });
                return result;
            } catch (cause) {
                const error: unknown = controller.signal.aborted ? controller.signal.reason : cause;
                if (active.current === request && mounted.current) {
                    const wasCancelled = isAbortError(error);
                    const canRetry = !wasCancelled && isRetryableTranscriptionError(error);
                    if (!canRetry) retryAudio.current = null;
                    publish({
                        ...request.job,
                        status: wasCancelled ? "cancelled" : "failed",
                        finishedAt: Date.now(),
                        error: wasCancelled ? null : error,
                        canRetry,
                    });
                }
                throw error;
            } finally {
                clearTimeout(timer);
                if (active.current === request) active.current = null;
            }
        },
        [publish, timeoutMs],
    );

    const retry = useCallback((): Promise<TranscriptionResponse> => {
        const audio = retryAudio.current;
        if (lastJob.current?.status !== "failed" || !lastJob.current.canRetry || !audio) {
            return Promise.reject(new Error("No retryable transcription job."));
        }
        return transcribe(audio, retryOptions.current);
    }, [transcribe]);

    const reset = useCallback(() => {
        cancel();
        publish(null);
    }, [cancel, publish]);

    return {
        transcribe,
        cancel,
        retry,
        reset,
        job,
        isPending: job?.status === "running",
        canRetry: job?.canRetry ?? false,
    };
}
