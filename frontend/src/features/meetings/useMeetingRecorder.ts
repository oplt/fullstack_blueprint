import { useCallback, useEffect, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";

import { queryKeys } from "@/lib/queryKeys";
import { useAudioRecorder } from "@/shared/speech/useAudioRecorder";
import type { SpeechStatus } from "@/shared/speech/types";

import { abortMeeting, getMeetingSegmentManifest, startMeeting, stopMeeting, uploadMeetingSegment } from "./api";

const MEETING_LIMITS = {
    maxAudioMs: 2 * 60 * 60 * 1_000,
    maxSessionMs: 4 * 60 * 60 * 1_000,
    maxAudioBytes: 500 * 1024 * 1024,
};
const UPLOAD_CHUNK_BYTES = 8 * 1024 * 1024;
const CHUNK_RETRY_DELAYS_MS = [250, 500, 1_000];

function delay(ms: number) {
    return new Promise((resolve) => setTimeout(resolve, ms));
}

function formatDuration(ms: number) {
    const totalSeconds = Math.floor(ms / 1000);
    const hours = Math.floor(totalSeconds / 3600);
    const minutes = Math.floor((totalSeconds % 3600) / 60);
    const seconds = totalSeconds % 60;
    return [hours, minutes, seconds].map((value) => String(value).padStart(2, "0")).join(":");
}

export function useMeetingRecorder(meetingId: string, currentRecordingId: string | null, userId?: string) {
    const queryClient = useQueryClient();
    const [error, setError] = useState("");
    const chunkQueue = useRef<Array<{ blob: Blob; sequence: number }>>([]);
    const nextSequence = useRef(0);
    const incrementalUploaded = useRef(false);
    const drainPromise = useRef<Promise<void> | null>(null);
    const recordingIdRef = useRef<string | null>(currentRecordingId);
    const drainChunksRef = useRef<() => Promise<void>>(async () => undefined);

    const drainChunks = useCallback(async (): Promise<void> => {
        if (drainPromise.current) return drainPromise.current;
        const run = (async () => {
            while (chunkQueue.current.length) {
                const recordingId = recordingIdRef.current;
                if (!recordingId) break;
                const item = chunkQueue.current[0]!;
                if (item.sequence < nextSequence.current) {
                    chunkQueue.current.shift();
                    continue;
                }
                if (item.sequence > nextSequence.current) break;
                let uploaded = false;
                for (const backoff of [0, ...CHUNK_RETRY_DELAYS_MS]) {
                    if (backoff) await delay(backoff);
                    try {
                        await uploadMeetingSegment(recordingId, item.blob, item.sequence);
                        uploaded = true;
                        break;
                    } catch {
                        uploaded = false;
                    }
                }
                if (!uploaded) {
                    setError("Meeting audio could not be uploaded. Keep this tab open and retry.");
                    break;
                }
                incrementalUploaded.current = true;
                nextSequence.current += 1;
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
        chunkQueue.current.push({ blob, sequence });
        void drainChunksRef.current();
    }, []);

    const recorder = useAudioRecorder(MEETING_LIMITS, {
        recoveryScope: userId ? `user:${userId}:meeting:${meetingId}` : undefined,
        onChunk,
    });
    const [recordingId, setRecordingId] = useState<string | null>(currentRecordingId);
    const [pendingUpload, setPendingUpload] = useState(false);
    const [uploading, setUploading] = useState(false);
    const [starting, setStarting] = useState(false);
    const startPending = useRef(false);
    const uploadController = useRef<AbortController | null>(null);
    const audio = recorder.audio;
    const reset = recorder.reset;
    const handledAudio = useRef<Blob | null>(null);
    const activeRecordingId = recordingId ?? currentRecordingId;
    useEffect(() => {
        recordingIdRef.current = activeRecordingId;
    }, [activeRecordingId]);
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

    async function recover(id: string) {
        let targetRecordingId = activeRecordingId;
        let reservedHere = false;
        try {
            if (!targetRecordingId) {
                const meeting = await startMeeting(meetingId);
                targetRecordingId = meeting.recording_id ?? null;
                if (targetRecordingId) {
                    recordingIdRef.current = targetRecordingId;
                    setRecordingId(targetRecordingId);
                    const manifest = await getMeetingSegmentManifest(targetRecordingId);
                    nextSequence.current = manifest.length;
                    reservedHere = true;
                }
            }
            const recovered = await recorder.recoverRecording(id);
            if (recovered) await refreshRecoveries();
            if (!recovered && reservedHere) await abortMeeting(meetingId, false);
            return recovered;
        } catch {
            if (reservedHere) {
                try {
                    await abortMeeting(meetingId, false);
                } catch {
                    /* best-effort compensation */
                }
            }
            return false;
        }
    }

    async function discard(id: string) {
        const discarded = await recorder.discardRecovery(id);
        if (discarded) await refreshRecoveries();
        return discarded;
    }

    useEffect(() => () => uploadController.current?.abort(), []);

    useEffect(() => {
        if (!pendingUpload || !activeRecordingId || !audio || handledAudio.current === audio) return;
        handledAudio.current = audio;
        setPendingUpload(false);
        setUploading(true);
        setError("");
        const controller = new AbortController();
        uploadController.current = controller;
        void (async () => {
            try {
                if (incrementalUploaded.current) {
                    await drainChunksRef.current();
                    if (chunkQueue.current.length) {
                        throw new Error("Incremental audio upload is incomplete");
                    }
                } else {
                    let sequence = 0;
                    for (let offset = 0; offset < audio.size; offset += UPLOAD_CHUNK_BYTES) {
                        await uploadMeetingSegment(
                            activeRecordingId,
                            audio.slice(offset, offset + UPLOAD_CHUNK_BYTES, audio.type),
                            sequence,
                            controller.signal,
                        );
                        sequence += 1;
                    }
                }
                await stopMeeting(meetingId);
                chunkQueue.current = [];
                nextSequence.current = 0;
                incrementalUploaded.current = false;
                if (!controller.signal.aborted) reset();
                await Promise.all([
                    queryClient.invalidateQueries({ queryKey: queryKeys.meetings.detail(meetingId) }),
                    queryClient.invalidateQueries({ queryKey: queryKeys.meetings.all }),
                ]);
            } catch {
                if (controller.signal.aborted) return;
                setError("The recording could not be uploaded. Keep this tab open and retry.");
            } finally {
                if (!controller.signal.aborted) setUploading(false);
                if (uploadController.current === controller) uploadController.current = null;
            }
        })();
    }, [activeRecordingId, meetingId, pendingUpload, queryClient, audio, reset]);

    async function start() {
        if (startPending.current || uploadController.current || audio) return;
        startPending.current = true;
        setStarting(true);
        setError("");
        try {
            chunkQueue.current = [];
            nextSequence.current = 0;
            incrementalUploaded.current = false;
            // Acquire the microphone and start the local capture before the
            // server reservation. A denied permission therefore cannot leave a
            // server recording stuck in "recording".
            const captured = await recorder.start();
            if (!captured) {
                setError("Recording did not start. Check microphone permissions and retry.");
                return;
            }
            try {
                const meeting = await startMeeting(meetingId);
                if (meeting.recording_id) {
                    recordingIdRef.current = meeting.recording_id;
                    setRecordingId(meeting.recording_id);
                    const manifest = await getMeetingSegmentManifest(meeting.recording_id);
                    nextSequence.current = manifest.length;
                    void drainChunksRef.current();
                }
            } catch {
                recorder.reset();
                setError("The meeting could not reserve recording. No audio was uploaded.");
            }
        } finally {
            startPending.current = false;
            setStarting(false);
        }
    }

    function stop() {
        setError("");
        setPendingUpload(true);
        recorder.stop();
    }

    // Automatic duration/size stop and recovered captures must schedule upload
    // without requiring a second user click.
    useEffect(() => {
        if (recorder.status === "recorded" && activeRecordingId && !uploading && !pendingUpload) {
            // This schedules the durable upload step after an automatic stop.
            // eslint-disable-next-line react-hooks/set-state-in-effect
            setPendingUpload(true);
        }
    }, [activeRecordingId, pendingUpload, recorder.status, uploading]);

    async function retryUpload() {
        if (!audio || !activeRecordingId || uploadController.current) return;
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
            chunkQueue.current = [];
            nextSequence.current = 0;
            incrementalUploaded.current = false;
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
