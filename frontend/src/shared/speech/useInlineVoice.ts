import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { isAbortError, transcriptionErrorMessage } from "./api";
import type { SpeechStatus } from "./types";
import { useAudioRecorder } from "./useAudioRecorder";
import { useTranscription } from "./useTranscription";

type Translate = (key: string, options?: { defaultValue?: string }) => string;

/**
 * Inline (composer) voice input built on the shared recorder + transcript
 * client. Recording produces a Blob; transcription consumes it as a separate
 * operation so this hook has no second microphone/waveform implementation.
 */
export function useInlineVoice(onTranscript: (text: string) => void) {
    const {
        waveformRef,
        status: recorderStatus,
        audio,
        elapsedMs,
        error: recorderError,
        start,
        stop,
        pause,
        resume,
        reset: resetRecorder,
    } = useAudioRecorder();
    const { transcribe, cancel: cancelTranscription } = useTranscription();
    const { t } = useTranslation();
    const translate = useMemo(() => t as unknown as Translate, [t]);
    const [transcribing, setTranscribing] = useState(false);
    const [transcribeError, setTranscribeError] = useState("");
    const [canRetry, setCanRetry] = useState(false);
    const handledBlob = useRef<Blob | null>(null);
    const transcriptRef = useRef(onTranscript);

    useEffect(() => {
        transcriptRef.current = onTranscript;
    }, [onTranscript]);

    const runTranscription = useCallback(
        async (blob: Blob) => {
            setTranscribing(true);
            setTranscribeError("");
            setCanRetry(false);
            try {
                const result = await transcribe(blob);
                const text = result.text.trim();
                if (!text) {
                    setTranscribeError(
                        translate("speech.noSpeech", {
                            defaultValue: "No speech detected. Try recording again.",
                        }),
                    );
                    setCanRetry(true);
                    return;
                }
                transcriptRef.current(text);
                resetRecorder();
            } catch (error) {
                if (isAbortError(error)) return;
                setTranscribeError(transcriptionErrorMessage(error, translate));
                setCanRetry(true);
            } finally {
                setTranscribing(false);
            }
        },
        [transcribe, resetRecorder, translate],
    );

    useEffect(() => {
        if (recorderStatus !== "recorded" || !audio || handledBlob.current === audio) return;
        handledBlob.current = audio;
        void runTranscription(audio);
    }, [recorderStatus, audio, runTranscription]);

    const retry = useCallback(() => {
        if (!audio) return;
        handledBlob.current = audio;
        void runTranscription(audio);
    }, [audio, runTranscription]);

    const cancel = useCallback(() => {
        cancelTranscription();
        handledBlob.current = null;
        setTranscribing(false);
        setTranscribeError("");
        setCanRetry(false);
        resetRecorder();
    }, [cancelTranscription, resetRecorder]);

    const togglePause = useCallback(() => {
        if (recorderStatus === "paused") resume();
        else if (recorderStatus === "recording") pause();
    }, [recorderStatus, resume, pause]);

    const status: SpeechStatus = transcribing ? "transcribing" : recorderStatus;

    return {
        waveformRef,
        status,
        elapsedMs,
        error: transcribeError || recorderError,
        canRetry,
        start,
        stop,
        togglePause,
        cancel,
        retry,
    };
}
