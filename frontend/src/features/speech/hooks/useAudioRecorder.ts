import { useEffect, useRef, useState } from "react";
import WaveSurfer from "wavesurfer.js";
import RecordPlugin from "wavesurfer.js/dist/plugins/record.esm.js";
import type { RecorderStatus } from "../types";

const MAX_DURATION_MS = 60_000;
const MAX_AUDIO_BYTES = 5 * 1024 * 1024;

export function useAudioRecorder() {
    const waveformRef = useRef<HTMLDivElement>(null);
    const sessionRef = useRef<{ start: () => Promise<void>; stop: () => void } | null>(null);
    const [status, setStatus] = useState<RecorderStatus>("idle");
    const [audio, setAudio] = useState<Blob | null>(null);
    const [elapsedMs, setElapsedMs] = useState(0);
    const [error, setError] = useState("");

    useEffect(() => {
        const container = waveformRef.current;
        if (!container) return;
        const wave = WaveSurfer.create({
            container,
            waveColor: getComputedStyle(container).color,
            interact: false,
            cursorWidth: 0,
        });
        const recorder = wave.registerPlugin(
            RecordPlugin.create({ renderRecordedAudio: false, scrollingWaveform: true }),
        );
        let disposed = false;
        let starting = false;
        let timer: ReturnType<typeof setTimeout> | undefined;
        const stop = () => {
            if (!recorder.isRecording()) return;
            setStatus("stopping");
            recorder.stopRecording();
        };
        const offProgress = recorder.on("record-progress", (duration) => {
            if (!disposed) setElapsedMs(duration);
        });
        const offEnd = recorder.on("record-end", (blob) => {
            clearTimeout(timer);
            recorder.stopMic();
            if (disposed) return;
            if (!blob.size || blob.size > MAX_AUDIO_BYTES) {
                setError("Recording is empty or exceeds 5 MiB.");
                setStatus("error");
                return;
            }
            setAudio(blob);
            setStatus("recorded");
        });
        const start = async () => {
            if (starting || disposed || recorder.isRecording()) return;
            starting = true;
            setAudio(null);
            setError("");
            setElapsedMs(0);
            setStatus("requesting");
            try {
                const stream = await recorder.startMic();
                if (disposed) {
                    stream.getTracks().forEach((track) => track.stop());
                    return;
                }
                await recorder.startRecording();
                if (disposed) return;
                setStatus("recording");
                timer = setTimeout(stop, MAX_DURATION_MS);
            } catch {
                recorder.stopMic();
                if (!disposed) {
                    setError("Microphone unavailable. Check browser permissions and HTTPS.");
                    setStatus("error");
                }
            } finally {
                starting = false;
                if (disposed) wave.destroy();
            }
        };
        sessionRef.current = { start, stop };
        return () => {
            disposed = true;
            clearTimeout(timer);
            sessionRef.current = null;
            offProgress();
            offEnd();
            recorder.stopRecording();
            recorder.stopMic();
            if (!starting) wave.destroy();
        };
    }, []);

    return {
        waveformRef,
        status,
        audio,
        elapsedMs,
        error,
        start: () => sessionRef.current?.start(),
        stop: () => sessionRef.current?.stop(),
    };
}
