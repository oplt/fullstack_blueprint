import { useEffect, useRef, useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { ArrowUp, CirclePause, LoaderCircle, Mic, Play, RotateCcw, Square, Trash2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { NativeSelect } from "@/components/ui/native-select";
import { StatusDot } from "@/components/ui/StatusDot";
import { Textarea } from "@/components/ui/textarea";
import type { SpeechLimits, SpeechStatus } from "@/shared/speech/types";
import { useInlineVoice } from "@/shared/speech/useInlineVoice";
import type { AssistantIntentMode } from "./AiAssistantContext";
import { AssistantModeSelector, type RetrievalMode } from "./AssistantModeSelector";
import type { AssistantCapabilities } from "./useAssistantCapabilities";

const MAX_PROMPT = 32_000;
export type VoiceSource = { recordingId: string; transcriptId: string };
type Props = {
    value: string;
    onChange: (value: string) => void;
    onSend: (text: string, voiceSources?: VoiceSource[], mcpConnectionId?: string) => void;
    retrievalMode?: RetrievalMode;
    onRetrievalModeChange?: (mode: RetrievalMode) => void;
    intentMode?: AssistantIntentMode;
    onIntentModeChange?: (mode: AssistantIntentMode) => void;
    assistantCapabilities?: AssistantCapabilities;
    mcpSources?: ReadonlyArray<{ id: string; label: string; toolCount: number }>;
    mcpConnectionId?: string;
    onMcpConnectionChange?: (connectionId: string) => void;
    recoveryScope?: string;
    initialVoiceSources?: VoiceSource[];
    onVoiceStatusChange?: (status: SpeechStatus) => void;
    onVoiceSourcesChange?: (sources: VoiceSource[]) => void;
    onStop: () => void;
    generating: boolean;
    speechEnabled: boolean;
    speechLimits?: SpeechLimits;
};

type InsertionAnchor = { value: string; offset: number };

function duration(ms: number) {
    const seconds = Math.floor(ms / 1000);
    return `${String(Math.floor(seconds / 60)).padStart(2, "0")}:${String(seconds % 60).padStart(2, "0")}`;
}

/** Preserve the entire existing draft, including selection and whitespace. */
function mergeTranscript(draft: string, transcript: string, anchor: InsertionAnchor | null) {
    const offset = anchor?.value === draft ? Math.max(0, Math.min(anchor.offset, draft.length)) : draft.length;
    const before = draft.slice(0, offset);
    const after = draft.slice(offset);
    const text = transcript.trim();
    const prefix = before && !/\s$/.test(before) && !/^[,.;:!?)]/.test(text) ? " " : "";
    const suffix = after && !/^\s/.test(after) && !/^[,.;:!?)]/.test(after) ? " " : "";
    const inserted = before + prefix + text;
    return { text: inserted + suffix + after, cursor: inserted.length };
}

// eslint-disable-next-line complexity
export function ChatComposer({
    value,
    onChange,
    onSend,
    retrievalMode = "auto",
    onRetrievalModeChange,
    intentMode = "auto",
    onIntentModeChange,
    assistantCapabilities,
    mcpSources = [],
    mcpConnectionId = "",
    onMcpConnectionChange,
    onStop,
    generating,
    speechEnabled,
    speechLimits,
    recoveryScope,
    initialVoiceSources = [],
    onVoiceStatusChange,
    onVoiceSourcesChange,
}: Props) {
    const { t } = useTranslation();
    const draft = useRef(value);
    const inputRef = useRef<HTMLTextAreaElement>(null);
    const anchorRef = useRef<InsertionAnchor | null>(null);
    const focusPosition = useRef<number | null>(null);
    const [voiceNotice, setVoiceNotice] = useState("");
    const [pendingTranscript, setPendingTranscript] = useState<string | null>(null);
    const [saveVoiceAudio, setSaveVoiceAudio] = useState(false);
    const voiceSourcesRef = useRef<VoiceSource[]>(initialVoiceSources);

    useEffect(() => {
        voiceSourcesRef.current = initialVoiceSources;
    }, [initialVoiceSources]);

    // Synchronize external changes (restored drafts, failed sends, chat updates).
    useEffect(() => {
        draft.current = value;
    }, [value]);

    const {
        waveformRef,
        status: voiceStatus,
        elapsedMs: voiceElapsedMs,
        error: voiceError,
        canRetry: voiceCanRetry,
        start: startVoice,
        stop: stopVoice,
        togglePause: togglePauseVoice,
        cancel: cancelVoice,
        retry: retryVoice,
        recoveries = [],
        listRecoveries = async () => [],
        recoverRecording = async () => false,
        discardRecovery = async () => false,
        recoveryError = "",
    } = useInlineVoice(
        (text) => {
            if (!text.trim()) return;
            if (generating) {
                // Preserve text if another component starts generation during capture.
                setPendingTranscript(text);
                return;
            }
            applyTranscript(text);
        },
        speechLimits,
        {
            persistenceMode: "chat",
            saveAudio: saveVoiceAudio,
            recoveryScope,
            onResult: (result) => {
                if (!result.recordingId || !result.transcriptId) return;
                const source = {
                    recordingId: result.recordingId,
                    transcriptId: result.transcriptId,
                };
                if (
                    !voiceSourcesRef.current.some(
                        (item) => item.recordingId === source.recordingId && item.transcriptId === source.transcriptId,
                    )
                ) {
                    voiceSourcesRef.current = [...voiceSourcesRef.current, source];
                    onVoiceSourcesChange?.(voiceSourcesRef.current);
                }
            },
        },
    );
    const recording = voiceStatus !== "idle";

    useEffect(() => {
        onVoiceStatusChange?.(voiceStatus);
    }, [onVoiceStatusChange, voiceStatus]);

    useEffect(() => {
        if (!speechEnabled || !recoveryScope) return;
        void listRecoveries();
    }, [listRecoveries, recoveryScope, speechEnabled]);

    // Focus only after the recorder has reset and the composer is visible.
    useEffect(() => {
        if (recording || generating || focusPosition.current === null) return;
        const frame = requestAnimationFrame(() => {
            const position = focusPosition.current;
            const input = inputRef.current;
            if (position === null || !input) return;
            focusPosition.current = null;
            input.focus();
            const cursor = Math.min(position, input.value.length);
            input.setSelectionRange(cursor, cursor);
        });
        return () => cancelAnimationFrame(frame);
    }, [recording, generating, value]);

    function update(text: string) {
        draft.current = text;
        onChange(text);
    }

    function applyTranscript(transcript: string) {
        if (!transcript.trim()) return;
        const merged = mergeTranscript(draft.current, transcript, anchorRef.current);
        if (merged.text.length > MAX_PROMPT) {
            // Never silently truncate a transcription or overwrite typed text.
            setPendingTranscript(transcript);
            setVoiceNotice(
                t("speech.limitReached", {
                    defaultValue:
                        "Your message is at the maximum length. Edit the transcript or prompt before inserting.",
                }),
            );
            return;
        }
        anchorRef.current = null;
        focusPosition.current = merged.cursor;
        update(merged.text);
        setPendingTranscript(null);
        setVoiceNotice("");
    }

    function discardTranscript() {
        anchorRef.current = null;
        voiceSourcesRef.current = [];
        onVoiceSourcesChange?.([]);
        setPendingTranscript(null);
        setVoiceNotice("");
    }

    function beginRecording() {
        draft.current = value;
        const input = inputRef.current;
        // Insert after a selection instead of deleting the selected text.
        anchorRef.current = { value, offset: input?.selectionEnd ?? value.length };
        focusPosition.current = null;
        setVoiceNotice("");
        void startVoice();
    }

    function discardRecording() {
        anchorRef.current = null;
        focusPosition.current = null;
        cancelVoice();
    }

    function submit(event: FormEvent) {
        event.preventDefault();
        if (recording || generating || pendingTranscript !== null || !value.trim() || value.length > MAX_PROMPT) return;
        const voiceSources = voiceSourcesRef.current;
        voiceSourcesRef.current = [];
        onSend(value.trim(), voiceSources.length ? voiceSources : undefined, mcpConnectionId || undefined);
        anchorRef.current = null;
        focusPosition.current = null;
        draft.current = "";
        setVoiceNotice("");
    }

    const recordHint = (() => {
        switch (voiceStatus) {
            case "paused":
                return t("speech.paused", { defaultValue: "Paused" });
            case "requesting":
                return t("speech.requesting", { defaultValue: "Allow microphone access" });
            case "transcribing":
                return t("speech.transcribing", { defaultValue: "Transcribing…" });
            case "stopping":
                return t("speech.stopping", { defaultValue: "Finishing…" });
            case "recorded":
                return t("speech.recordingReady", { defaultValue: "Recording ready" });
            case "error":
                return t("speech.error", { defaultValue: "Recording failed" });
            default:
                return t("speech.recording", { defaultValue: "Recording" });
        }
    })();

    return (
        <form
            className="min-w-0 shrink-0 rounded-lg border border-border bg-card p-3 focus-within:border-ring focus-within:outline-[length:var(--focus-ring-width)] focus-within:outline-offset-(--focus-ring-offset) focus-within:outline-ring/45"
            onSubmit={submit}
        >
            <div hidden={recording}>
                {(mcpSources.length > 0 || mcpConnectionId) && (
                    <div className="mb-3 flex flex-col gap-2 rounded-md border border-border bg-muted/20 p-3">
                        <label htmlFor="ai-mcp-source" className="text-xs/4 font-medium">
                            External source
                        </label>
                        <NativeSelect
                            id="ai-mcp-source"
                            value={mcpConnectionId}
                            disabled={generating}
                            onChange={(event) => onMcpConnectionChange?.(event.target.value)}
                        >
                            <option value="">Blueprint tools only</option>
                            {mcpConnectionId && !mcpSources.some((source) => source.id === mcpConnectionId) && (
                                <option value={mcpConnectionId} disabled>
                                    Connection unavailable; choose another
                                </option>
                            )}
                            {mcpSources.map((source) => (
                                <option key={source.id} value={source.id}>
                                    {source.label} · {source.toolCount} approved tools
                                </option>
                            ))}
                        </NativeSelect>
                        {mcpConnectionId && (
                            <p className="text-xs/4 text-warning-foreground" role="status">
                                External data will be sent to the selected service for this turn. RAG and page context
                                are disabled.
                            </p>
                        )}
                    </div>
                )}
                <Textarea
                    ref={inputRef}
                    className="m-0 block w-full min-h-(--control-height) max-h-48 resize-none overflow-y-auto border-0 bg-transparent p-0 text-base/6 shadow-none outline-hidden field-sizing-content focus-visible:outline-none focus-visible:shadow-none"
                    aria-label={t("ai.chat.inputLabel", { defaultValue: "AI message" })}
                    placeholder={t("ai.chat.inputPlaceholder", { defaultValue: "Ask anything or start speaking..." })}
                    rows={1}
                    value={value}
                    maxLength={MAX_PROMPT}
                    disabled={generating}
                    onChange={(event) => update(event.currentTarget.value)}
                    onKeyDown={(event) => {
                        if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
                            event.preventDefault();
                            event.currentTarget.form?.requestSubmit();
                        }
                    }}
                />
                <div className="mt-2 flex flex-wrap items-center justify-between gap-2">
                    {(onRetrievalModeChange || onIntentModeChange) && (
                        <AssistantModeSelector
                            value={retrievalMode}
                            onChange={onRetrievalModeChange ?? (() => undefined)}
                            intentMode={intentMode}
                            onIntentModeChange={onIntentModeChange ?? (() => undefined)}
                            capabilities={assistantCapabilities}
                            disabled={generating}
                            externalSelected={Boolean(mcpConnectionId)}
                        />
                    )}
                    <div className="ml-auto flex items-center gap-2">
                        {speechEnabled && (
                            <Button
                                type="button"
                                variant="ghost"
                                size="icon"
                                aria-label={t("speech.record", { defaultValue: "Record voice" })}
                                disabled={generating || pendingTranscript !== null}
                                onClick={beginRecording}
                            >
                                <Mic />
                            </Button>
                        )}
                        {generating ? (
                            <Button
                                type="button"
                                variant="destructive"
                                size="icon"
                                aria-label={t("ai.chat.stop", { defaultValue: "Stop response" })}
                                onClick={onStop}
                            >
                                <Square />
                            </Button>
                        ) : (
                            <Button
                                type="submit"
                                size="icon"
                                aria-label={t("ai.chat.send", { defaultValue: "Send message" })}
                                disabled={!value.trim() || value.length > MAX_PROMPT || pendingTranscript !== null}
                            >
                                <ArrowUp />
                            </Button>
                        )}
                    </div>
                </div>
                {/* Review is now a fallback, not a mandatory step for dictation. */}
                {pendingTranscript !== null && (
                    <div className="mt-2 grid gap-2 rounded-lg border border-border bg-muted/20 p-2">
                        <Textarea
                            className="text-xs/4"
                            aria-label={t("speech.editTranscript", { defaultValue: "Edit transcription" })}
                            value={pendingTranscript}
                            onChange={(event) => setPendingTranscript(event.currentTarget.value)}
                            rows={3}
                        />
                        <div className="flex items-center justify-end gap-2">
                            <Button type="button" variant="ghost" onClick={discardTranscript}>
                                {t("speech.discardTranscript", { defaultValue: "Discard transcript" })}
                            </Button>
                            <Button
                                type="button"
                                onClick={() => applyTranscript(pendingTranscript)}
                                disabled={generating || !pendingTranscript.trim()}
                            >
                                {t("speech.insert", { defaultValue: "Insert text" })}
                            </Button>
                        </div>
                    </div>
                )}
            </div>
            {/* Keep the waveform target mounted; the Record plugin owns its canvas. */}
            <div hidden={!recording}>
                <div className="flex items-center justify-between gap-2">
                    <span className="flex items-center gap-2 text-sm/5" role="status">
                        <StatusDot tone="recording" />
                        {recordHint}
                    </span>
                    <span className="tabular-nums text-xs/4">{duration(voiceElapsedMs)}</span>
                </div>
                <div ref={waveformRef} className="w-full min-h-14 m-3 text-link" aria-hidden="true" />
                <div className="flex items-center justify-center gap-4">
                    <Button
                        type="button"
                        variant="ghost"
                        size="icon"
                        aria-label={t("speech.discard", { defaultValue: "Discard recording" })}
                        onClick={discardRecording}
                    >
                        <Trash2 />
                    </Button>
                    <Button
                        type="button"
                        variant="destructive"
                        size="icon"
                        aria-label={t("speech.stop", { defaultValue: "Stop and transcribe" })}
                        disabled={voiceStatus !== "recording" && voiceStatus !== "paused"}
                        onClick={stopVoice}
                    >
                        {voiceStatus === "transcribing" ? <LoaderCircle className="animate-spin" /> : <Square />}
                    </Button>
                    {voiceCanRetry ? (
                        <Button
                            type="button"
                            variant="ghost"
                            size="icon"
                            aria-label={t("speech.retryTranscription", { defaultValue: "Retry transcription" })}
                            disabled={voiceStatus === "transcribing"}
                            onClick={retryVoice}
                        >
                            <RotateCcw />
                        </Button>
                    ) : (
                        <Button
                            type="button"
                            variant="ghost"
                            size="icon"
                            aria-label={
                                voiceStatus === "paused"
                                    ? t("speech.resume", { defaultValue: "Resume recording" })
                                    : t("speech.pause", { defaultValue: "Pause recording" })
                            }
                            disabled={voiceStatus !== "recording" && voiceStatus !== "paused"}
                            onClick={togglePauseVoice}
                        >
                            {voiceStatus === "paused" ? <Play /> : <CirclePause />}
                        </Button>
                    )}
                </div>
                <label className="flex items-center justify-center gap-2 text-xs/4 text-muted-foreground">
                    <Checkbox checked={saveVoiceAudio} onCheckedChange={setSaveVoiceAudio} disabled={generating} />
                    {t("speech.saveAudio", { defaultValue: "Keep original audio" })}
                </label>
                <p className="text-center text-xs/4 text-muted-foreground">
                    {t("speech.hint", {
                        defaultValue: "Audio is sent to the configured transcription provider when stopped.",
                    })}
                </p>
            </div>
            {voiceError && (
                <p role="alert" className="text-xs/4 text-destructive-deep">
                    {voiceError}
                </p>
            )}
            {recoveryError && (
                <p role="alert" className="text-xs/4 text-destructive-deep">
                    {recoveryError}
                </p>
            )}
            {recoveries.length > 0 && (
                <div role="status" className="flex flex-col gap-2 rounded-4 border p-3">
                    <span className="text-xs/4 text-muted-foreground">
                        {t("speech.recoveries", { defaultValue: "Recoverable recordings" })}
                    </span>
                    {recoveries.map((item) => (
                        <div key={item.id} className="flex items-center justify-between gap-3">
                            <span className="text-xs/4">
                                {new Date(item.createdAt).toLocaleString()} · {duration(item.elapsedMs)}
                            </span>
                            <span className="flex gap-2">
                                <Button
                                    type="button"
                                    size="sm"
                                    variant="secondary"
                                    onClick={() => void recoverRecording(item.id)}
                                >
                                    {t("speech.recover", { defaultValue: "Recover" })}
                                </Button>
                                <Button
                                    type="button"
                                    size="sm"
                                    variant="ghost"
                                    onClick={() => void discardRecovery(item.id)}
                                >
                                    {t("speech.discardRecovery", { defaultValue: "Discard" })}
                                </Button>
                            </span>
                        </div>
                    ))}
                </div>
            )}
            {voiceNotice && (
                <p role="status" className="text-xs/4 text-muted-foreground">
                    {voiceNotice}
                </p>
            )}
        </form>
    );
}
