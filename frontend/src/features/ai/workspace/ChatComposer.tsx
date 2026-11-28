import { useRef, useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { ArrowUp, CirclePause, LoaderCircle, Mic, Play, RotateCcw, Square, Trash2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { useInlineVoice } from "@/shared/speech/useInlineVoice";

const MAX_PROMPT = 32_000;
type Props = {
    value: string;
    onChange: (value: string) => void;
    onSend: (text: string) => void;
    onStop: () => void;
    generating: boolean;
    speechEnabled: boolean;
};

function duration(ms: number) {
    const seconds = Math.floor(ms / 1000);
    return `${String(Math.floor(seconds / 60)).padStart(2, "0")}:${String(seconds % 60).padStart(2, "0")}`;
}

// eslint-disable-next-line complexity
export function ChatComposer({ value, onChange, onSend, onStop, generating, speechEnabled }: Props) {
    const { t } = useTranslation();
    const draft = useRef(value);
    const inputRef = useRef<HTMLTextAreaElement>(null);
    const [limitNotice, setLimitNotice] = useState("");
    const voice = useInlineVoice((text) => {
        const combined = [draft.current.trimEnd(), text].filter(Boolean).join(" ");
        if (combined.length > MAX_PROMPT) {
            update(combined.slice(0, MAX_PROMPT));
            setLimitNotice(
                t("speech.limitReached", {
                    defaultValue: "Your message is at the maximum length. Some transcribed text was not inserted.",
                }),
            );
        } else {
            update(combined);
            setLimitNotice("");
        }
        requestAnimationFrame(() => inputRef.current?.focus());
    });
    const recording = voice.status !== "idle";

    function update(text: string) {
        draft.current = text;
        onChange(text);
    }

    function submit(event: FormEvent) {
        event.preventDefault();
        if (recording || generating || !value.trim()) return;
        onSend(value.trim());
        draft.current = "";
        setLimitNotice("");
    }

    const recordHint = (() => {
        switch (voice.status) {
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
                    rows={2}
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
                <div className="flex items-center justify-between gap-ui-xs">
                    <div />
                    <div className="flex items-center gap-ui-xs">
                        {speechEnabled && (
                            <Button
                                type="button"
                                variant="ghost"
                                size="icon"
                                aria-label={t("speech.record", { defaultValue: "Record voice" })}
                                disabled={generating}
                                onClick={() => {
                                    draft.current = value;
                                    void voice.start();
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
                                disabled={!value.trim()}
                            >
                                <ArrowUp />
                            </Button>
                        )}
                    </div>
                </div>
            </div>
            {/* Keep the waveform target mounted; the Record plugin owns its canvas. */}
            <div hidden={!recording}>
                <div className="flex items-center justify-between gap-ui-xs">
                    <span className="flex items-center gap-ui-xs text-body-md" role="status">
                        <span className="ui-ai-chat-record-dot" aria-hidden="true" />
                        {recordHint}
                    </span>
                    <span className="tabular-nums text-body-sm">{duration(voice.elapsedMs)}</span>
                </div>
                <div ref={voice.waveformRef} className="ui-ai-chat-waveform" aria-hidden="true" />
                <div className="flex items-center justify-center gap-ui-md">
                    <Button
                        type="button"
                        variant="ghost"
                        size="icon"
                        aria-label={t("speech.discard", { defaultValue: "Discard recording" })}
                        onClick={voice.cancel}
                    >
                        <Trash2 />
                    </Button>
                    <Button
                        type="button"
                        variant="destructive"
                        size="icon"
                        className="ui-ai-chat-stop"
                        aria-label={t("speech.stop", { defaultValue: "Stop and transcribe" })}
                        disabled={voice.status !== "recording" && voice.status !== "paused"}
                        onClick={voice.stop}
                    >
                        {voice.status === "transcribing" ? <LoaderCircle className="animate-spin" /> : <Square />}
                    </Button>
                    {voice.canRetry ? (
                        <Button
                            type="button"
                            variant="ghost"
                            size="icon"
                            aria-label={t("speech.retryTranscription", { defaultValue: "Retry transcription" })}
                            onClick={voice.retry}
                        >
                            <RotateCcw />
                        </Button>
                    ) : (
                        <Button
                            type="button"
                            variant="ghost"
                            size="icon"
                            aria-label={
                                voice.status === "paused"
                                    ? t("speech.resume", { defaultValue: "Resume recording" })
                                    : t("speech.pause", { defaultValue: "Pause recording" })
                            }
                            disabled={voice.status !== "recording" && voice.status !== "paused"}
                            onClick={voice.togglePause}
                        >
                            {voice.status === "paused" ? <Play /> : <CirclePause />}
                        </Button>
                    )}
                </div>
                <p className="text-center text-body-sm text-muted-foreground">
                    {t("speech.hint", {
                        defaultValue: "Audio is sent to the configured transcription provider when stopped.",
                    })}
                </p>
            </div>
            {voice.error && (
                <p role="alert" className="text-body-sm text-destructive-deep">
                    {voice.error}
                </p>
            )}
            {limitNotice && (
                <p role="status" className="text-body-sm text-muted-foreground">
                    {limitNotice}
                </p>
            )}
        </form>
    );
}
