import { useRef, useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { ArrowUp, CirclePause, LoaderCircle, Mic, Play, RotateCcw, Square, Trash2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import type { SpeechLimits } from "@/shared/speech/types";
import { useInlineVoice } from "@/shared/speech/useInlineVoice";

const MAX_PROMPT = 32_000;
type Props = {
    value: string;
    onChange: (value: string) => void;
    onSend: (text: string) => void;
    onStop: () => void;
    generating: boolean;
    speechEnabled: boolean;
    speechLimits?: SpeechLimits;
};

function duration(ms: number) {
    const seconds = Math.floor(ms / 1000);
    return `${String(Math.floor(seconds / 60)).padStart(2, "0")}:${String(seconds % 60).padStart(2, "0")}`;
}

// eslint-disable-next-line complexity
export function ChatComposer({ value, onChange, onSend, onStop, generating, speechEnabled, speechLimits }: Props) {
    const { t } = useTranslation();
    const draft = useRef(value);
    const inputRef = useRef<HTMLTextAreaElement>(null);
    const [voiceNotice, setVoiceNotice] = useState("");
    const [pendingTranscript, setPendingTranscript] = useState<string | null>(null);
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
    } = useInlineVoice((text) => {
        setPendingTranscript(text);
        setVoiceNotice("");
    }, speechLimits);
    const recording = voiceStatus !== "idle";

    function update(text: string) {
        draft.current = text;
        onChange(text);
    }

    function insertTranscript() {
        if (pendingTranscript === null) return;
        const combined = [draft.current.trimEnd(), pendingTranscript.trim()].filter(Boolean).join(" ");
        if (combined.length > MAX_PROMPT) {
            setVoiceNotice(
                t("speech.limitReached", {
                    defaultValue:
                        "Your message is at the maximum length. Edit the transcript or prompt before inserting.",
                }),
            );
            return;
        }
        update(combined);
        setPendingTranscript(null);
        setVoiceNotice("");
        requestAnimationFrame(() => inputRef.current?.focus());
    }

    function discardTranscript() {
        setPendingTranscript(null);
        setVoiceNotice("");
    }

    function submit(event: FormEvent) {
        event.preventDefault();
        if (recording || generating || pendingTranscript !== null || !value.trim()) return;
        onSend(value.trim());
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
            default:
                return t("speech.recording", { defaultValue: "Recording" });
        }
    })();

    return (
        <form className="ui-ai-chat-composer" onSubmit={submit}>
            <div hidden={recording}>
                <Textarea
                    ref={inputRef}
                    className="ui-ai-chat-input"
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
                <div className="ui-ai-chat-actions">
                    <div />
                    <div className="flex items-center gap-ui-xs">
                        {speechEnabled && (
                            <Button
                                type="button"
                                variant="ghost"
                                size="icon"
                                aria-label={t("speech.record", { defaultValue: "Record voice" })}
                                disabled={generating || pendingTranscript !== null}
                                onClick={() => {
                                    draft.current = value;
                                    void startVoice();
                                }}
                            >
                                <Mic />
                            </Button>
                        )}
                        {generating ? (
                            <Button
                                type="button"
                                variant="destructive"
                                size="icon"
                                className="ui-ai-chat-stop"
                                aria-label={t("ai.chat.stop", { defaultValue: "Stop response" })}
                                onClick={onStop}
                            >
                                <Square />
                            </Button>
                        ) : (
                            <Button
                                type="submit"
                                size="icon"
                                className="ui-ai-chat-send"
                                aria-label={t("ai.chat.send", { defaultValue: "Send message" })}
                                disabled={!value.trim() || pendingTranscript !== null}
                            >
                                <ArrowUp />
                            </Button>
                        )}
                    </div>
                </div>
                {pendingTranscript !== null && (
                    <div className="mt-ui-xs grid gap-ui-xs rounded-lg border border-border bg-muted/20 p-ui-xs">
                        <Textarea
                            className="text-body-sm"
                            aria-label={t("speech.editTranscript", { defaultValue: "Edit transcription" })}
                            value={pendingTranscript}
                            onChange={(event) => setPendingTranscript(event.currentTarget.value)}
                            rows={3}
                        />
                        <div className="flex items-center justify-end gap-ui-xs">
                            <Button type="button" variant="ghost" onClick={discardTranscript}>
                                {t("speech.discardTranscript", { defaultValue: "Discard transcript" })}
                            </Button>
                            <Button type="button" onClick={insertTranscript} disabled={!pendingTranscript.trim()}>
                                {t("speech.insert", { defaultValue: "Insert text" })}
                            </Button>
                        </div>
                    </div>
                )}
            </div>
            {/* Keep the waveform target mounted; the Record plugin owns its canvas. */}
            <div hidden={!recording}>
                <div className="flex items-center justify-between gap-ui-xs">
                    <span className="flex items-center gap-ui-xs text-body-md" role="status">
                        <span className="ui-ai-chat-record-dot" aria-hidden="true" />
                        {recordHint}
                    </span>
                    <span className="tabular-nums text-body-sm">{duration(voiceElapsedMs)}</span>
                </div>
                <div ref={waveformRef} className="ui-ai-chat-waveform" aria-hidden="true" />
                <div className="flex items-center justify-center gap-ui-md">
                    <Button
                        type="button"
                        variant="ghost"
                        size="icon"
                        aria-label={t("speech.discard", { defaultValue: "Discard recording" })}
                        onClick={cancelVoice}
                    >
                        <Trash2 />
                    </Button>
                    <Button
                        type="button"
                        variant="destructive"
                        size="icon"
                        className="ui-ai-chat-stop"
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
                <p className="text-center text-body-sm text-muted-foreground">
                    {t("speech.hint", {
                        defaultValue: "Audio is sent to the configured transcription provider when stopped.",
                    })}
                </p>
            </div>
            {voiceError && (
                <p role="alert" className="text-body-sm text-destructive-deep">
                    {voiceError}
                </p>
            )}
            {voiceNotice && (
                <p role="status" className="text-body-sm text-muted-foreground">
                    {voiceNotice}
                </p>
            )}
        </form>
    );
}
