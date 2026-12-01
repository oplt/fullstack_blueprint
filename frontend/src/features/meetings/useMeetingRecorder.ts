import { useCallback, useEffect, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";

import { queryKeys } from "@/lib/queryKeys";
import { useAudioRecorder } from "@/shared/speech/useAudioRecorder";
import type { SpeechStatus } from "@/shared/speech/types";

import { startMeeting, stopMeeting, uploadMeetingSegment } from "./api";

const MEETING_LIMITS = {
    maxAudioMs: 2 * 60 * 60 * 1_000,
    maxSessionMs: 4 * 60 * 60 * 1_000,
    maxAudioBytes: 500 * 1024 * 1024,
};
const UPLOAD_CHUNK_BYTES = 8 * 1024 * 1024;

function formatDuration(ms: number) {
    const totalSeconds = Math.floor(ms / 1000);
    const hours = Math.floor(totalSeconds / 3600);
    const minutes = Math.floor((totalSeconds % 3600) / 60);
    const seconds = totalSeconds % 60;
    return [hours, minutes, seconds].map((value) => String(value).padStart(2, "0")).join(":");
}

export function useMeetingRecorder(meetingId: string, currentRecordingId: string | null, userId?: string) {
    const queryClient = useQueryClient();
    const recorder = useAudioRecorder(MEETING_LIMITS, {
        recoveryScope: userId ? `user:${userId}:meeting:${meetingId}` : undefined,
    });
    const [recordingId, setRecordingId] = useState<string | null>(currentRecordingId);
    const [pendingUpload, setPendingUpload] = useState(false);
    const [uploading, setUploading] = useState(false);
    const [starting, setStarting] = useState(false);
    const startPending = useRef(false);
    const uploadController = useRef<AbortController | null>(null);
    const audio = recorder.audio;
    const reset = recorder.reset;
    const [error, setError] = useState("");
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

    async function recover(id: string) {
        const recovered = await recorder.recoverRecording(id);
        if (recovered) await refreshRecoveries();
        return recovered;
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
                await stopMeeting(meetingId);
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
            const meeting = await startMeeting(meetingId);
            if (meeting.recording_id) setRecordingId(meeting.recording_id);
            await recorder.start();
        } catch {
            setError("The meeting could not start recording.");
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

    async function retryUpload() {
        if (!audio || !activeRecordingId || uploadController.current) return;
        handledAudio.current = null;
        setPendingUpload(true);
    }

    const recording = recorder.status === "recording" || recorder.status === "paused";
    const busy = starting || pendingUpload || uploading || recorder.status === "requesting" || recorder.status === "stopping";

    useEffect(() => {
        if (!recording && !pendingUpload && !uploading && !audio) return;
        const warn = (event: BeforeUnloadEvent) => { event.preventDefault(); event.returnValue = ""; };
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
        retryUpload,
        reset: recorder.reset,
    };
}
