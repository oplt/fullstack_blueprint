import { useCallback, useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { isAbortError, isRetryableTranscriptionError, transcriptionErrorMessage } from "./api";
import type { SpeechLimits, SpeechStatus } from "./types";
import { useAudioRecorder } from "./useAudioRecorder";
import { useTranscription } from "./useTranscription";

type Translate = (key: string, options?: { defaultValue?: string }) => string;

export type VoiceTranscript = {
    /** Client-generated ID, stable across retries of the same recording. */
    id: string;
    text: string;
    provider: string;
    model: string;
    createdAt: string;
    /** Recorder estimate, not a server-validated media duration. */
    durationMs: number;
    audioBytes: number;
    mimeType: string;
    /** Present when the backend persisted this recording. */
    recordingId?: string;
    transcriptId?: string;
    language?: string | null;
};

export type VoiceSaveStatus = "disabled" | "idle" | "saving" | "saved" | "failed";

export type VoicePersistence = {
    save: (result: VoiceTranscript, audio: Blob, signal: AbortSignal) => void | Promise<void>;
};

export type InlineVoiceOptions = {
    /** Optional structured callback; the original text callback remains compatible. */
    onResult?: (result: VoiceTranscript) => void;
    /** Explicit opt-in. Omit for private dictation or when no safe storage is configured. */
    persistence?: VoicePersistence;
};

/**
 * Optional bounded, browser-local TEXT autosave. Scope must identify the signed-in
 * user and tenant; it is a namespace, not an authorization boundary. Do not use
 * this adapter for confidential/shared-device recordings. No audio is stored.
 * Expired entries are pruned when reading or writing; use server storage for
 * durable, enforceable retention and cross-device access.
 */
export function createLocalVoiceStore(scope: string) {
    if (!scope.trim()) throw new Error("Voice storage requires a non-empty user/tenant scope.");
    const key = `blueprint.voice.transcripts.v1:${encodeURIComponent(scope)}`;
    const retentionMs = 7 * 24 * 60 * 60 * 1000;
    const maxEntries = 50;

    function read(): VoiceTranscript[] {
        const raw = localStorage.getItem(key);
        const parsed: unknown = raw ? JSON.parse(raw) : [];
        if (!Array.isArray(parsed)) throw new Error("Invalid local voice storage.");
        const cutoff = Date.now() - retentionMs;
        return (parsed as VoiceTranscript[])
            .filter((item) => item && typeof item.id === "string" && typeof item.text === "string" && Date.parse(item.createdAt) >= cutoff)
            .slice(0, maxEntries);
    }

    return {
        save(result: VoiceTranscript, _audio: Blob, signal: AbortSignal) {
            signal.throwIfAborted();
            const entries = read().filter((item) => item.id !== result.id);
            localStorage.setItem(key, JSON.stringify([result, ...entries].slice(0, maxEntries)));
        },
        list(): VoiceTranscript[] {
            const entries = read();
            localStorage.setItem(key, JSON.stringify(entries));
            return entries;
        },
        remove(id: string) {
            localStorage.setItem(key, JSON.stringify(read().filter((item) => item.id !== id)));
        },
        clear() {
            localStorage.removeItem(key);
        },
    };
}

/**
 * Record once, transcribe once, deliver editable text and optional structured
 * metadata. A failed save never forces another billable transcription.
 */
export function useInlineVoice(
    onTranscript: (text: string) => void,
    limits?: SpeechLimits,
    options?: InlineVoiceOptions,
) {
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
    } = useAudioRecorder(limits);
    const { transcribe, cancel: cancelTranscription } = useTranscription();
    const { t } = useTranslation();
    const translate = t as unknown as Translate;
    const [transcribing, setTranscribing] = useState(false);
    const [transcribeError, setTranscribeError] = useState("");
    const [canRetry, setCanRetry] = useState(false);
    const [result, setResult] = useState<VoiceTranscript | null>(null);
    const [saveStatus, setSaveStatus] = useState<VoiceSaveStatus>(options?.persistence ? "idle" : "disabled");
    const [saveError, setSaveError] = useState("");
    const handledBlob = useRef<Blob | null>(null);
    const source = useRef<{ blob: Blob; id: string; createdAt: string; durationMs: number } | null>(null);
    const callbackRef = useRef(onTranscript);
    const optionsRef = useRef(options);
    const generation = useRef(0);
    const running = useRef(false);
    const saveController = useRef<AbortController | null>(null);
    const pendingSave = useRef<{ result: VoiceTranscript; audio: Blob; persistence: VoicePersistence } | null>(null);

    useEffect(() => {
        callbackRef.current = onTranscript;
        optionsRef.current = options;
    }, [onTranscript, options]);

    useEffect(() => () => {
        generation.current += 1;
        running.current = false;
        handledBlob.current = null;
        saveController.current?.abort();
        pendingSave.current = null;
    }, []);

    useEffect(() => {
        if (audio === null) {
            handledBlob.current = null;
            source.current = null;
        }
    }, [audio]);

    const persist = useCallback(async (token: number) => {
        const entry = pendingSave.current;
        if (!entry || saveController.current) return;
        const controller = new AbortController();
        saveController.current = controller;
        setSaveStatus("saving");
        setSaveError("");
        try {
            await entry.persistence.save(entry.result, entry.audio, controller.signal);
            controller.signal.throwIfAborted();
            if (token !== generation.current) return;
            pendingSave.current = null;
            setSaveStatus("saved");
        } catch {
            if (token !== generation.current || controller.signal.aborted) return;
            setSaveStatus("failed");
            setSaveError(translate("speech.saveFailed", { defaultValue: "Transcript is ready, but could not be saved. Retry saving or copy the text." }));
        } finally {
            if (saveController.current === controller) saveController.current = null;
        }
    }, [translate]);

    // eslint-disable-next-line complexity
    const runTranscription = useCallback(async (blob: Blob, durationMs: number) => {
        if (running.current) return;
        running.current = true;
        const token = ++generation.current;
        if (source.current?.blob !== blob) {
            source.current = { blob, id: crypto.randomUUID(), createdAt: new Date().toISOString(), durationMs };
        }
        const recording = source.current;
        const persistence = optionsRef.current?.persistence;
        setTranscribing(true);
        setTranscribeError("");
        setCanRetry(false);
        let response;
        try {
            response = await transcribe(blob);
            if (token !== generation.current) return;
            const text = response.text.trim();
            if (!text) {
                setTranscribeError(translate("speech.noSpeech", { defaultValue: "No speech detected. Try recording again." }));
                return;
            }
        } catch (error) {
            if (token !== generation.current || isAbortError(error)) return;
            const timedOut = error instanceof Error && error.name === "TranscriptionTimeoutError";
            setTranscribeError(timedOut
                ? translate("speech.errors.timeout", { defaultValue: "Transcription timed out." })
                : transcriptionErrorMessage(error, translate));
            setCanRetry(isRetryableTranscriptionError(error));
            return;
        } finally {
            if (token === generation.current) {
                running.current = false;
                setTranscribing(false);
            }
        }
        if (token !== generation.current) return;
        const transcript: VoiceTranscript = {
            id: recording.id,
            text: response.text.trim(),
            provider: response.provider,
            model: response.model,
            createdAt: recording.createdAt,
            durationMs: recording.durationMs,
            audioBytes: blob.size,
            mimeType: blob.type,
            ...(response.recording_id ? { recordingId: response.recording_id } : {}),
            ...(response.transcript_id ? { transcriptId: response.transcript_id } : {}),
            language: response.language ?? null,
        };
        setResult(transcript);
        if (persistence) {
            pendingSave.current = { result: transcript, audio: blob, persistence };
            // Saving and transcription are independent. A failed save can be retried
            // without asking the STT provider to process the same recording again.
            void persist(token);
        }
        resetRecorder();
        callbackRef.current(transcript.text);
        optionsRef.current?.onResult?.(transcript);
    }, [transcribe, resetRecorder, translate, persist]);

    useEffect(() => {
        if (recorderStatus !== "recorded" || !audio || handledBlob.current === audio) return;
        handledBlob.current = audio;
        void runTranscription(audio, elapsedMs);
    }, [recorderStatus, audio, elapsedMs, runTranscription]);

    const retry = useCallback(async () => {
        if (!audio || !canRetry || running.current) return;
        await runTranscription(audio, elapsedMs);
    }, [audio, canRetry, elapsedMs, runTranscription]);

    const retrySave = useCallback(() => persist(generation.current), [persist]);

    const cancel = useCallback(() => {
        generation.current += 1;
        running.current = false;
        cancelTranscription();
        saveController.current?.abort();
        saveController.current = null;
        pendingSave.current = null;
        source.current = null;
        setTranscribing(false);
        setTranscribeError("");
        setCanRetry(false);
        setSaveError("");
        setSaveStatus(optionsRef.current?.persistence ? "idle" : "disabled");
        setResult(null);
        resetRecorder();
    }, [cancelTranscription, resetRecorder]);

    const startVoice = useCallback(async () => {
        // Do not replace an unsaved result silently. Allow retrySave or explicit cancel.
        if (running.current || saveController.current || pendingSave.current) return;
        setResult(null);
        setSaveStatus(optionsRef.current?.persistence ? "idle" : "disabled");
        setSaveError("");
        setTranscribeError("");
        setCanRetry(false);
        await start();
    }, [start]);

    const togglePause = useCallback(() => {
        if (recorderStatus === "paused") resume();
        else if (recorderStatus === "recording") pause();
    }, [recorderStatus, resume, pause]);

    const status: SpeechStatus = transcribing ? "transcribing" : recorderStatus;
    return {
        waveformRef,
        status,
        elapsedMs,
        error: transcribeError || recorderError || saveError,
        canRetry,
        start: startVoice,
        stop,
        togglePause,
        cancel,
        retry,
        result,
        saveStatus,
        saveError,
        retrySave,
    };
}
