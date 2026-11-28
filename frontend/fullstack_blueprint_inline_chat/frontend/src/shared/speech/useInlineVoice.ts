import { useEffect, useRef, useState } from "react";
import WaveSurfer from "wavesurfer.js";
import RecordPlugin from "wavesurfer.js/dist/plugins/record.esm.js";
import { transcribeAudio } from "@/api/speech";

export type VoiceStatus = "idle" | "requesting" | "recording" | "paused" | "stopping" | "transcribing";
const MAX_MS = 60_000;
const MAX_BYTES = 5 * 1024 * 1024;
type Session = {
    wave: WaveSurfer;
    recorder: RecordPlugin;
    controller: AbortController;
    timer?: ReturnType<typeof setTimeout>;
    starting: boolean;
};

function release(session: Session) {
    clearTimeout(session.timer);
    session.recorder.stopMic();
    if (!session.starting) session.wave.destroy();
}

export function useInlineVoice(onTranscript: (text: string) => void) {
    const waveformRef = useRef<HTMLDivElement>(null);
    const active = useRef<Session | null>(null);
    const [status, setStatus] = useState<VoiceStatus>("idle");
    const [elapsedMs, setElapsedMs] = useState(0);
    const [error, setError] = useState("");

    useEffect(() => () => {
        const session = active.current;
        active.current = null;
        if (session) {
            session.controller.abort();
            release(session);
        }
    }, []);

    function cancel() {
        const session = active.current;
        active.current = null;
        if (session) {
            session.controller.abort();
            release(session);
        }
        setStatus("idle");
        setElapsedMs(0);
        setError("");
    }

    function stop() {
        const session = active.current;
        if (!session || !session.recorder.isActive()) return;
        clearTimeout(session.timer);
        setStatus("stopping");
        session.recorder.stopRecording();
    }

    function togglePause() {
        const recorder = active.current?.recorder;
        if (recorder?.isPaused()) {
            recorder.resumeRecording();
            setStatus("recording");
        } else if (recorder?.isRecording()) {
            recorder.pauseRecording();
            setStatus("paused");
        }
    }

    async function finish(session: Session, audio: Blob) {
        if (active.current !== session) return;
        clearTimeout(session.timer);
        session.recorder.stopMic();
        setStatus("transcribing");
        try {
            if (!audio.size || audio.size > MAX_BYTES) throw new Error("Invalid recording size");
            const result = await transcribeAudio(audio, session.controller.signal);
            if (active.current !== session) return;
            const text = result.text.trim();
            if (!text) throw new Error("Empty transcription");
            onTranscript(text);
        } catch {
            if (active.current === session) setError("Could not transcribe the recording. Please try again.");
        } finally {
            if (active.current === session) {
                active.current = null;
                release(session);
                setStatus("idle");
            }
        }
    }

    async function start() {
        const container = waveformRef.current;
        if (active.current || !container) return;
        setError("");
        setElapsedMs(0);
        setStatus("requesting");
        let session: Session | undefined;
        try {
            const wave = WaveSurfer.create({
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
            const recorder = wave.registerPlugin(RecordPlugin.create({
                renderRecordedAudio: false,
                scrollingWaveform: true,
                scrollingWaveformWindow: 5,
            }));
            const current: Session = { wave, recorder, controller: new AbortController(), starting: true };
            session = current;
            active.current = current;
            recorder.on("record-progress", (ms) => {
                if (active.current === current) setElapsedMs(ms);
            });
            recorder.on("record-end", (blob) => { void finish(current, blob); });
            const stream = await recorder.startMic();
            if (active.current !== current) {
                stream.getTracks().forEach((track) => track.stop());
                return;
            }
            await recorder.startRecording();
            if (active.current !== current) return;
            setStatus("recording");
            current.timer = setTimeout(stop, MAX_MS);
        } catch {
            if (!session || active.current === session) {
                setError("Microphone unavailable. Check your browser permissions and HTTPS.");
                setStatus("idle");
                active.current = null;
            }
        } finally {
            if (session) {
                session.starting = false;
                if (active.current !== session) release(session);
            }
        }
    }

    return { waveformRef, status, elapsedMs, error, start, stop, togglePause, cancel };
}
