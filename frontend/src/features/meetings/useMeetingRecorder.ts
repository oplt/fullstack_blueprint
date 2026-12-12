import { useCallback, useEffect, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";

import { queryKeys } from "@/lib/queryKeys";
import { ApiError } from "@/lib/api";
import { useAudioRecorder } from "@/shared/speech/useAudioRecorder";
import type { SpeechStatus } from "@/shared/speech/types";

import {
    abortMeeting,
    getMeeting,
    getMeetingSegmentManifest,
    startMeeting,
    stopMeeting,
    uploadMeetingSegment,
} from "./api";

const MEETING_LIMITS = {
    maxAudioMs: 2 * 60 * 60 * 1_000,
    maxSessionMs: 4 * 60 * 60 * 1_000,
    maxAudioBytes: 500 * 1024 * 1024,
};
const UPLOAD_CHUNK_BYTES = 8 * 1024 * 1024;
const MAX_PENDING_BYTES = UPLOAD_CHUNK_BYTES * 4;
const CHUNK_RETRY_DELAYS_MS = [250, 500, 1_000];
const MAX_RETRY_AFTER_MS = 5_000;
type Chunk = { blob: Blob; sequence: number };
type UploadSession = {
    recordingId: string;
    nextSequence: number;
    ready: boolean;
    failed: boolean;
    failureMessage?: string;
    controller: AbortController;
};

function delay(ms: number, signal: AbortSignal): Promise<void> {
    return new Promise((resolve) => {
        if (signal.aborted) return resolve();
        const timer = window.setTimeout(done, ms);
        signal.addEventListener("abort", done, { once: true });
        function done() {
            window.clearTimeout(timer);
            signal.removeEventListener("abort", done);
            resolve();
        }
    });
}

async function digest(blob: Blob): Promise<string> {
    const bytes = new Uint8Array(await crypto.subtle.digest("SHA-256", await blob.arrayBuffer()));
    return Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
}

async function reconcileManifest(
    manifest: { sequence: number; sha256: string; size_bytes: number }[],
    chunks: Chunk[],
): Promise<number> {
    for (const [index, segment] of manifest.entries()) {
        const local = chunks[index];
        if (
            segment.sequence !== index ||
            !local ||
            local.sequence !== index ||
            local.blob.size !== segment.size_bytes ||
            (await digest(local.blob)) !== segment.sha256
        ) {
            throw new Error("Recorded audio does not match the segments already uploaded.");
        }
    }
    return manifest.length;
}

function retryable(error: unknown): boolean {
    return !(error instanceof ApiError) || error.status === 408 || error.status === 429 || error.status >= 500;
}

function uploadError(error: unknown): string {
    if (error instanceof ApiError && !retryable(error)) return error.message;
    return "Meeting audio could not be uploaded. Keep this tab open and retry.";
}

async function prepareRecoveredUpload(
    recordingId: string,
    captureId: string,
    recorder: ReturnType<typeof useAudioRecorder>,
    signal: AbortSignal,
) {
    const manifest = await getMeetingSegmentManifest(recordingId, signal);
    const upload = await recorder.recoveryUpload(captureId);
    if (manifest.length && (!upload.chunks.length || !upload.complete)) {
        throw new Error("This local recovery cannot safely resume the existing audio upload.");
    }
    const nextSequence = await reconcileManifest(manifest, upload.chunks);
    return {
        nextSequence,
        chunks: upload.complete ? upload.chunks.filter((chunk) => chunk.sequence >= nextSequence) : [],
        captured: upload.complete ? upload.chunks : [],
    };
}

function formatDuration(ms: number) {
    const totalSeconds = Math.floor(ms / 1000);
    const hours = Math.floor(totalSeconds / 3600);
    const minutes = Math.floor((totalSeconds % 3600) / 60);
    const seconds = totalSeconds % 60;
    return [hours, minutes, seconds].map((value) => String(value).padStart(2, "0")).join(":");
}

function cannotStartCapture(
    pending: boolean,
    uploading: boolean,
    draining: boolean,
    hasAudio: boolean,
    status: SpeechStatus,
) {
    return pending || uploading || draining || hasAudio || status === "recording" || status === "paused";
}

export function useMeetingRecorder(meetingId: string, currentRecordingId: string | null, userId?: string) {
    const queryClient = useQueryClient();
    const [error, setError] = useState("");
    const chunkQueue = useRef<Chunk[]>([]);
    const capturedChunks = useRef<Chunk[]>([]);
    const sessionRef = useRef<UploadSession | null>(null);
    const lifecycleRef = useRef<AbortController | null>(null);
    const drainPromise = useRef<Promise<void> | null>(null);
    const drainChunksRef = useRef<() => Promise<void>>(async () => undefined);
    const stopCaptureRef = useRef<() => void>(() => undefined);
    const backpressureStop = useRef(false);

    const drainChunks = useCallback(async (): Promise<void> => {
        if (drainPromise.current) return drainPromise.current;
        const session = sessionRef.current;
        if (!session?.ready || session.failed || session.controller.signal.aborted) return;
        // eslint-disable-next-line complexity
        const run = (async () => {
            while (sessionRef.current === session && !session.controller.signal.aborted && chunkQueue.current.length) {
                const item = chunkQueue.current[0]!;
                if (item.sequence < session.nextSequence) {
                    chunkQueue.current.shift();
                    continue;
                }
                if (item.sequence > session.nextSequence) {
                    session.failed = true;
                    session.failureMessage = "Recorded audio has a missing segment.";
                    setError(session.failureMessage);
                    return;
                }
                let uploaded = false;
                let retryAfter = 0;
                for (const backoff of [0, ...CHUNK_RETRY_DELAYS_MS]) {
                    if (backoff) await delay(Math.max(backoff, retryAfter), session.controller.signal);
                    if (sessionRef.current !== session || session.controller.signal.aborted) return;
                    try {
                        await uploadMeetingSegment(
                            session.recordingId,
                            item.blob,
                            item.sequence,
                            session.controller.signal,
                        );
                        uploaded = true;
                        break;
                    } catch (error) {
                        retryAfter =
                            error instanceof ApiError ? Math.min(error.retryAfterMs ?? 0, MAX_RETRY_AFTER_MS) : 0;
                        if (!retryable(error) || backoff === CHUNK_RETRY_DELAYS_MS.at(-1)) {
                            session.failed = true;
                            session.failureMessage = uploadError(error);
                            if (!session.controller.signal.aborted) setError(session.failureMessage);
                            return;
                        }
                        uploaded = false;
                    }
                }
                if (!uploaded || sessionRef.current !== session || session.controller.signal.aborted) return;
                session.nextSequence += 1;
                chunkQueue.current.shift();
            }
        })();
        drainPromise.current = run;
        try {
            await run;
        } finally {
            drainPromise.current = null;
        }
    }, []);
    useEffect(() => {
        drainChunksRef.current = drainChunks;
    }, [drainChunks]);

    const onChunk = useCallback((blob: Blob, sequence: number) => {
        if (!lifecycleRef.current || lifecycleRef.current.signal.aborted) return;
        const chunk = { blob, sequence };
        capturedChunks.current.push(chunk);
        chunkQueue.current.push(chunk);
        if (
            !backpressureStop.current &&
            chunkQueue.current.reduce((total, pending) => total + pending.blob.size, 0) > MAX_PENDING_BYTES
        ) {
            backpressureStop.current = true;
            setError("Recording stopped because audio upload fell behind. Keep this tab open and retry the upload.");
            stopCaptureRef.current();
        }
        void drainChunksRef.current();
    }, []);

    const recorder = useAudioRecorder(MEETING_LIMITS, {
        recoveryScope: userId ? `user:${userId}:meeting:${meetingId}` : undefined,
        onChunk,
    });
    useEffect(() => {
        stopCaptureRef.current = recorder.stop;
    }, [recorder.stop]);
    const [recordingId, setRecordingId] = useState<string | null>(currentRecordingId);
    const [pendingUpload, setPendingUpload] = useState(false);
    const [uploading, setUploading] = useState(false);
    const [starting, setStarting] = useState(false);
    const startPending = useRef(false);
    const autoScheduled = useRef(false);
    const audio = recorder.audio;
    const reset = recorder.reset;
    const handledAudio = useRef<Blob | null>(null);
    const activeRecordingId = recordingId ?? currentRecordingId;
    const [recoveries, setRecoveries] = useState<Awaited<ReturnType<typeof recorder.listRecoveries>>>([]);
    const listRecoveries = recorder.listRecoveries;

    const refreshRecoveries = useCallback(async () => {
        setRecoveries(await listRecoveries());
    }, [listRecoveries]);

    useEffect(() => {
        let active = true;
        void listRecoveries().then((items) => {
            if (active) setRecoveries(items);
        });
        return () => {
            active = false;
        };
    }, [listRecoveries]);

    // eslint-disable-next-line complexity
    async function recover(id: string) {
        if (startPending.current || drainPromise.current || uploading || sessionRef.current || audio) return false;
        const signal = lifecycleRef.current?.signal;
        if (!signal || signal.aborted) return false;
        startPending.current = true;
        setStarting(true);
        try {
            const latest = await getMeeting(meetingId, { signal });
            if (signal.aborted) return false;
            if (activeRecordingId && latest.recording_id !== activeRecordingId) {
                throw new Error("The meeting recording changed. Reload before recovering local audio.");
            }
            let targetRecordingId = latest.status === "recording" ? latest.recording_id : null;
            if (latest.status === "scheduled" && !activeRecordingId) {
                const meeting = await startMeeting(meetingId, signal);
                if (signal.aborted) return false;
                targetRecordingId = meeting.recording_id ?? null;
                if (targetRecordingId) setRecordingId(targetRecordingId);
            }
            if (!targetRecordingId) throw new Error("Recording reservation failed");
            const upload = await prepareRecoveredUpload(targetRecordingId, id, recorder, signal);
            if (signal.aborted) return false;
            setRecordingId(targetRecordingId);
            sessionRef.current = {
                recordingId: targetRecordingId,
                nextSequence: upload.nextSequence,
                ready: true,
                failed: false,
                controller: new AbortController(),
            };
            chunkQueue.current = upload.chunks;
            capturedChunks.current = upload.captured;
            backpressureStop.current = false;
            const recovered = await recorder.recoverRecording(id);
            if (signal.aborted) return false;
            autoScheduled.current = false;
            if (recovered) setPendingUpload(true);
            else {
                sessionRef.current?.controller.abort();
                sessionRef.current = null;
                chunkQueue.current = [];
                capturedChunks.current = [];
            }
            if (recovered) await refreshRecoveries();
            return recovered;
        } catch (recoveryError) {
            if (!signal.aborted) {
                setError(recoveryError instanceof Error ? recoveryError.message : "Meeting recovery failed.");
            }
            return false;
        } finally {
            startPending.current = false;
            if (!signal.aborted) setStarting(false);
        }
    }

    async function reserveRecording(signal: AbortSignal) {
        try {
            const meeting = await startMeeting(meetingId, signal);
            if (signal.aborted) return;
            if (!meeting.recording_id) throw new Error("Recording reservation did not return an ID.");
            setRecordingId(meeting.recording_id);
            const manifest = await getMeetingSegmentManifest(meeting.recording_id, signal);
            if (signal.aborted) return;
            const nextSequence = await reconcileManifest(manifest, capturedChunks.current);
            if (signal.aborted) return;
            sessionRef.current = {
                recordingId: meeting.recording_id,
                nextSequence,
                ready: true,
                failed: false,
                controller: new AbortController(),
            };
            void drainChunksRef.current();
        } catch (error) {
            if (signal.aborted) return;
            recorder.stop();
            setError(
                error instanceof Error
                    ? error.message
                    : "Recording reservation failed. Local audio remains available for recovery.",
            );
        }
    }

    async function discard(id: string) {
        const discarded = await recorder.discardRecovery(id);
        if (discarded) await refreshRecoveries();
        return discarded;
    }

    useEffect(() => {
        const lifecycle = new AbortController();
        lifecycleRef.current = lifecycle;
        return () => {
            lifecycle.abort();
            sessionRef.current?.controller.abort();
            if (lifecycleRef.current === lifecycle) lifecycleRef.current = null;
        };
    }, []);

    useEffect(() => {
        const session = sessionRef.current;
        if (!pendingUpload || !session?.ready || !audio || handledAudio.current === audio) return;
        handledAudio.current = audio;
        setPendingUpload(false);
        setUploading(true);
        if (!session.failed) setError("");
        // eslint-disable-next-line complexity
        void (async () => {
            try {
                if (!capturedChunks.current.length) {
                    if (session.nextSequence !== 0) throw new Error("Existing audio cannot use a new segment layout.");
                    for (let offset = 0; offset < audio.size; offset += UPLOAD_CHUNK_BYTES) {
                        const chunk = {
                            blob: audio.slice(offset, offset + UPLOAD_CHUNK_BYTES, audio.type),
                            sequence: capturedChunks.current.length,
                        };
                        capturedChunks.current.push(chunk);
                        chunkQueue.current.push(chunk);
                    }
                } else if (capturedChunks.current.reduce((total, chunk) => total + chunk.blob.size, 0) !== audio.size) {
                    throw new Error(
                        "Recorded chunks do not cover the complete audio. The local recording was retained.",
                    );
                }
                await drainChunksRef.current();
                if (sessionRef.current !== session || session.controller.signal.aborted) return;
                if (session.failed || chunkQueue.current.length)
                    throw new Error(session.failureMessage ?? "Audio upload is incomplete. Retry to resume it.");
                try {
                    await stopMeeting(meetingId);
                } catch (error) {
                    const meeting = await getMeeting(meetingId).catch(() => null);
                    if (
                        !meeting ||
                        meeting.recording_id !== session.recordingId ||
                        !["processing", "ready", "completed"].includes(meeting.status)
                    )
                        throw error;
                }
                if (sessionRef.current !== session || session.controller.signal.aborted) return;
                chunkQueue.current = [];
                capturedChunks.current = [];
                sessionRef.current = null;
                reset();
                await Promise.all([
                    queryClient.invalidateQueries({ queryKey: queryKeys.meetings.detail(meetingId) }),
                    queryClient.invalidateQueries({ queryKey: queryKeys.meetings.all }),
                ]);
            } catch (error) {
                if (session.controller.signal.aborted) return;
                setError(
                    error instanceof Error
                        ? error.message
                        : "The recording could not be uploaded. Keep this tab open and retry.",
                );
            } finally {
                if (!session.controller.signal.aborted) setUploading(false);
            }
        })();
    }, [meetingId, pendingUpload, queryClient, audio, reset]);

    async function start() {
        const signal = lifecycleRef.current?.signal;
        if (!signal || signal.aborted) return;
        if (
            sessionRef.current ||
            cannotStartCapture(
                startPending.current,
                uploading,
                Boolean(drainPromise.current),
                Boolean(audio),
                recorder.status,
            )
        )
            return;
        startPending.current = true;
        setStarting(true);
        setError("");
        try {
            chunkQueue.current = [];
            capturedChunks.current = [];
            backpressureStop.current = false;
            autoScheduled.current = false;
            // Acquire the microphone and start the local capture before the
            // server reservation. A denied permission therefore cannot leave a
            // server recording stuck in "recording".
            const captured = await recorder.start();
            if (signal.aborted) return;
            if (!captured) {
                setError("Recording did not start. Check microphone permissions and retry.");
                return;
            }
            await reserveRecording(signal);
        } finally {
            startPending.current = false;
            if (!signal.aborted) setStarting(false);
        }
    }

    function stop() {
        setError("");
        setPendingUpload(true);
        recorder.stop();
    }

    // Automatic duration/size stop must schedule upload
    // without requiring a second user click.
    useEffect(() => {
        if (!starting && recorder.status === "recorded" && sessionRef.current?.ready && !autoScheduled.current) {
            autoScheduled.current = true;
            // This schedules the durable upload step after an automatic stop.
            setPendingUpload(true);
        }
    }, [recorder.status, starting]);

    useEffect(() => {
        if ((recorder.status === "recorded" || recorder.status === "error") && !sessionRef.current?.ready) {
            void refreshRecoveries();
        }
    }, [recorder.status, refreshRecoveries]);

    async function retryUpload() {
        if (!audio || !sessionRef.current?.ready || uploading) return;
        sessionRef.current.failed = false;
        sessionRef.current.failureMessage = undefined;
        handledAudio.current = null;
        setPendingUpload(true);
    }

    async function abort() {
        if (!window.confirm("Discard this meeting recording and its local audio? This cannot be undone.")) {
            return;
        }
        setError("");
        try {
            await abortMeeting(meetingId, true);
            sessionRef.current?.controller.abort();
            sessionRef.current = null;
            setRecordingId(null);
            chunkQueue.current = [];
            capturedChunks.current = [];
            backpressureStop.current = false;
            recorder.reset();
            await refreshRecoveries();
            await queryClient.invalidateQueries({ queryKey: queryKeys.meetings.detail(meetingId) });
            await queryClient.invalidateQueries({ queryKey: queryKeys.meetings.all });
        } catch {
            setError("The recording could not be aborted. Try again after reloading the current status.");
        }
    }

    const recording = recorder.status === "recording" || recorder.status === "paused";
    const busy =
        starting || pendingUpload || uploading || recorder.status === "requesting" || recorder.status === "stopping";

    useEffect(() => {
        if (!recording && !pendingUpload && !uploading && !audio) return;
        const warn = (event: BeforeUnloadEvent) => {
            event.preventDefault();
            event.returnValue = "";
        };
        window.addEventListener("beforeunload", warn);
        return () => window.removeEventListener("beforeunload", warn);
    }, [recording, pendingUpload, uploading, audio]);

    return {
        status: recorder.status as SpeechStatus,
        statusLabel: uploading ? "Uploading meeting audio" : recorder.status,
        recording,
        hasReservation: Boolean(activeRecordingId),
        busy,
        error: error || recorder.error,
        waveformRef: recorder.waveformRef,
        durationMs: recorder.elapsedMs,
        formattedDuration: formatDuration(recorder.elapsedMs),
        audioReady: Boolean(recorder.audio),
        recoveries,
        recoveryError: recorder.recoveryError,
        recover,
        discardRecovery: discard,
        start,
        stop,
        abort,
        retryUpload,
        reset: recorder.reset,
    };
}
