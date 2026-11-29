import { useCallback, useEffect, useRef, useState } from "react";
import WaveSurfer from "wavesurfer.js";
import RecordPlugin from "wavesurfer.js/dist/plugins/record.esm.js";
import type { SpeechLimits, SpeechStatus } from "./types";

/** Actual recorded audio limit. */
const MAX_AUDIO_MS = 60_000;
/** Total microphone session limit, including pauses. */
const MAX_SESSION_MS = 120_000;
/** Maximum wait for a final record-end event after stopping. */
const STOP_WATCHDOG_MS = 5_000;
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
    stopWatchdog?: ReturnType<typeof setTimeout>;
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
    clearTimeout(session.stopWatchdog);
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
export function useAudioRecorder(limits?: SpeechLimits) {
    const maxAudioMs = limits?.maxAudioMs ?? MAX_AUDIO_MS;
    const maxSessionMs =
        limits?.maxSessionMs ?? (limits?.maxAudioMs ? Math.max(maxAudioMs * 2, 60_000) : MAX_SESSION_MS);
    const maxAudioBytes = limits?.maxAudioBytes ?? MAX_AUDIO_BYTES;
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

    const fail = useCallback((session: Session, message: string) => {
        setError(message);
        setStatus("error");
        dispose(session);
        if (sessionRef.current === session) sessionRef.current = null;
    }, []);

    const stop = useCallback(() => {
        const session = sessionRef.current;
        if (!session || session.disposed || session.finishing) return;
        session.finishing = true;
        setStatus("stopping");
        session.stopWatchdog = setTimeout(() => {
            if (sessionRef.current !== session || session.recorded) return;
            fail(session, "Recording could not be finalized. Please try again.");
        }, STOP_WATCHDOG_MS);
        try {
            session.recorder.stopRecording();
        } catch {
            fail(session, "Recording could not be stopped.");
        }
    }, [fail]);

    const pause = useCallback(() => {
        const session = sessionRef.current;
        if (!session || session.disposed) return;
        try {
            if (session.recorder.isRecording()) {
                session.recorder.pauseRecording();
                setStatus("paused");
            }
        } catch {
            fail(session, "Recording could not be paused.");
        }
    }, [fail]);

    const resume = useCallback(() => {
        const session = sessionRef.current;
        if (!session || session.disposed) return;
        try {
            if (session.recorder.isPaused()) {
                session.recorder.resumeRecording();
                setStatus("recording");
            }
        } catch {
            fail(session, "Recording could not be resumed.");
        }
    }, [fail]);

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
        let wave: WaveSurfer | null = null;
        let session: Session | null = null;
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
            const recorder = wave.registerPlugin(
                RecordPlugin.create({
                    renderRecordedAudio: false,
                    scrollingWaveform: true,
                    scrollingWaveformWindow: 5,
                }),
            );
            const current: Session = {
                wave,
                recorder,
                disposed: false,
                finishing: false,
                micStopped: false,
                recorded: false,
                listeners: [],
                stop: () => stop(),
            };
            session = current;
            sessionRef.current = current;

            current.listeners.push(
                recorder.on("record-progress", (ms) => {
                    if (sessionRef.current !== current || current.disposed) return;
                    const seconds = Math.floor(ms / 1000);
                    setElapsedMs((previous) => (Math.floor(previous / 1000) === seconds ? previous : ms));
                    if (ms >= maxAudioMs) current.stop();
                }),
                recorder.on("record-end", (blob) => {
                    if (current.recorded || current.disposed) return;
                    current.recorded = true;
                    current.finishing = true;
                    clearTimeout(current.sessionTimer);
                    clearTimeout(current.stopWatchdog);
                    stopMicOnce(current);
                    if (!blob.size || blob.size > maxAudioBytes) {
                        fail(current, blob.size ? "Recording exceeds the maximum size." : "Recording is empty.");
                        return;
                    }
                    setAudio(blob);
                    setStatus("recorded");
                }),
            );

            const stream = await recorder.startMic();
            if (sessionRef.current !== current || current.disposed) {
                stream.getTracks().forEach((track) => track.stop());
                return;
            }
            const track = stream.getAudioTracks()[0];
            if (track) {
                const onEnded = () => {
                    if (sessionRef.current !== current || current.disposed || current.recorded) return;
                    fail(current, "Microphone disconnected.");
                };
                track.addEventListener("ended", onEnded);
                current.listeners.push(() => track.removeEventListener("ended", onEnded));
            }

            await recorder.startRecording();
            if (sessionRef.current !== current || current.disposed) return;
            setStatus("recording");
            current.sessionTimer = setTimeout(() => {
                if (sessionRef.current === current) stop();
            }, maxSessionMs);
        } catch {
            if (session) {
                dispose(session);
                if (sessionRef.current === session) sessionRef.current = null;
            } else if (wave) {
                try {
                    wave.destroy();
                } catch {
                    /* waveform may already be destroyed */
                }
            }
            if (attemptRef.current === attempt) {
                setError("Microphone unavailable. Check your browser permissions and HTTPS.");
                setStatus("error");
            }
        }
    }, [stop, fail, maxAudioMs, maxSessionMs, maxAudioBytes]);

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
