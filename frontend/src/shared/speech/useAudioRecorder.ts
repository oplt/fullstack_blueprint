import { useCallback, useEffect, useRef, useState } from "react";
import WaveSurfer from "wavesurfer.js";
import RecordPlugin from "wavesurfer.js/dist/plugins/record.esm.js";
import type { SpeechStatus } from "./types";

/** Actual recorded audio limit. */
const MAX_AUDIO_MS = 60_000;
/** Total microphone session limit, including pauses. */
const MAX_SESSION_MS = 120_000;
const MAX_AUDIO_BYTES = 5 * 1024 * 1024;

type Session = {
    wave: WaveSurfer;
    recorder: RecordPlugin;
    disposed: boolean;
    finishing: boolean;
    micStopped: boolean;
    recorded: boolean;
    stop: () => void;
    sessionTimer?: ReturnType<typeof setTimeout>;
    listeners: Array<() => void>;
};

function nextFrame(): Promise<void> {
    if (typeof requestAnimationFrame !== "function") return Promise.resolve();
    return new Promise((resolve) => {
        requestAnimationFrame(() => requestAnimationFrame(() => resolve()));
    });
}

function stopMicOnce(session: Session) {
    if (session.micStopped) return;
    session.micStopped = true;
    try {
        session.recorder.stopMic();
    } catch {
        /* microphone may already be released */
    }
}

function dispose(session: Session) {
    if (session.disposed) return;
    session.disposed = true;
    clearTimeout(session.sessionTimer);
    for (const off of session.listeners) off();
    session.listeners = [];
    stopMicOnce(session);
    try {
        session.recorder.stopRecording();
    } catch {
        /* recording may already be stopped */
    }
    try {
        session.wave.destroy();
    } catch {
        /* waveform may already be destroyed */
    }
}

/**
 * Shared low-level recorder. It owns the microphone, waveform and timers and
 * produces a Blob. Transcription is a separate concern (see useTranscription)
 * so inline chat, dialogs and other text fields reuse the same lifecycle.
 */
export function useAudioRecorder() {
    const waveformRef = useRef<HTMLDivElement>(null);
    const sessionRef = useRef<Session | null>(null);
    const attemptRef = useRef(0);
    const [status, setStatus] = useState<SpeechStatus>("idle");
    const [audio, setAudio] = useState<Blob | null>(null);
    const [elapsedMs, setElapsedMs] = useState(0);
    const [error, setError] = useState("");

    const reset = useCallback(() => {
        attemptRef.current += 1;
        const session = sessionRef.current;
        sessionRef.current = null;
        if (session) dispose(session);
        setStatus("idle");
        setAudio(null);
        setElapsedMs(0);
        setError("");
    }, []);

    useEffect(() => {
        return () => {
            attemptRef.current += 1;
            const session = sessionRef.current;
            sessionRef.current = null;
            if (session) dispose(session);
        };
    }, []);

    const stop = useCallback(() => {
        const session = sessionRef.current;
        if (!session || session.disposed || session.finishing) return;
        session.finishing = true;
        setStatus("stopping");
        try {
            session.recorder.stopRecording();
        } catch {
            setError("Recording could not be stopped.");
            setStatus("error");
        }
    }, []);

    const pause = useCallback(() => {
        const recorder = sessionRef.current?.recorder;
        if (recorder?.isRecording()) {
            recorder.pauseRecording();
            setStatus("paused");
        }
    }, []);

    const resume = useCallback(() => {
        const recorder = sessionRef.current?.recorder;
        if (recorder?.isPaused()) {
            recorder.resumeRecording();
            setStatus("recording");
        }
    }, []);

    // eslint-disable-next-line complexity
    const start = useCallback(async () => {
        if (sessionRef.current) return;
        if (!waveformRef.current) return;

        const attempt = ++attemptRef.current;
        setError("");
        setAudio(null);
        setElapsedMs(0);
        setStatus("requesting");

        // The waveform container is often hidden until recording starts. Wait
        // for React to commit and the browser to lay it out before WaveSurfer
        // measures its dimensions.
        await nextFrame();
        if (attemptRef.current !== attempt || !waveformRef.current) return;

        const container = waveformRef.current;
        let wave: WaveSurfer;
        try {
            wave = WaveSurfer.create({
                container,
                height: 56,
                waveColor: getComputedStyle(container).color,
                progressColor: getComputedStyle(container).color,
                barWidth: 3,
                barGap: 3,
                barRadius: 2,
                cursorWidth: 0,
                interact: false,
            });
        } catch {
            if (attemptRef.current === attempt) {
                setError("Microphone unavailable. Check your browser permissions and HTTPS.");
                setStatus("idle");
            }
            return;
        }

        const recorder = wave.registerPlugin(
            RecordPlugin.create({
                renderRecordedAudio: false,
                scrollingWaveform: true,
                scrollingWaveformWindow: 5,
            }),
        );
        const session: Session = {
            wave,
            recorder,
            disposed: false,
            finishing: false,
            micStopped: false,
            recorded: false,
            listeners: [],
            stop: () => stop(),
        };
        session.listeners.push(
            recorder.on("record-progress", (ms) => {
                if (sessionRef.current !== session || session.disposed) return;
                const seconds = Math.floor(ms / 1000);
                setElapsedMs((previous) => (Math.floor(previous / 1000) === seconds ? previous : ms));
                if (ms >= MAX_AUDIO_MS) session.stop();
            }),
            recorder.on("record-end", (blob) => {
                if (session.recorded || session.disposed) return;
                session.recorded = true;
                session.finishing = true;
                clearTimeout(session.sessionTimer);
                stopMicOnce(session);
                if (!blob.size || blob.size > MAX_AUDIO_BYTES) {
                    setError(blob.size ? "Recording exceeds the maximum size." : "Recording is empty.");
                    setStatus("error");
                    dispose(session);
                    if (sessionRef.current === session) sessionRef.current = null;
                    return;
                }
                setAudio(blob);
                setStatus("recorded");
            }),
        );
        sessionRef.current = session;

        try {
            const stream = await recorder.startMic();
            if (sessionRef.current !== session || session.disposed) {
                stream.getTracks().forEach((track) => track.stop());
                return;
            }
            await recorder.startRecording();
            if (sessionRef.current !== session || session.disposed) return;
            setStatus("recording");
            session.sessionTimer = setTimeout(() => {
                if (sessionRef.current === session) stop();
            }, MAX_SESSION_MS);
        } catch {
            if (sessionRef.current !== session) return;
            setError("Microphone unavailable. Check your browser permissions and HTTPS.");
            setStatus("error");
            dispose(session);
            sessionRef.current = null;
        }
    }, [stop]);

    return {
        waveformRef,
        status,
        audio,
        elapsedMs,
        error,
        start,
        stop,
        pause,
        resume,
        reset,
    };
}
