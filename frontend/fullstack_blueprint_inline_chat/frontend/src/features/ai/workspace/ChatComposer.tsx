import { useRef, useState, type FormEvent } from "react";
import { ArrowUp, CirclePause, LoaderCircle, Mic, Paperclip, Play, Square, Trash2 } from "lucide-react";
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

export function ChatComposer({ value, onChange, onSend, onStop, generating, speechEnabled }: Props) {
    const draft = useRef(value);
    const inputRef = useRef<HTMLTextAreaElement>(null);
    const [attachmentNotice, setAttachmentNotice] = useState("");
    const voice = useInlineVoice((text) => {
        const next = [draft.current.trimEnd(), text].filter(Boolean).join(" ");
        onChange(next.slice(0, MAX_PROMPT));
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
        setAttachmentNotice("");
    }

    return (
        <form className="ui-ai-chat-composer" onSubmit={submit}>
            <div hidden={recording}>
                <Textarea
                    ref={inputRef}
                    className="ui-ai-chat-input"
                    aria-label="AI message"
                    placeholder="Ask anything or start speaking..."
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
                    <Button type="button" variant="ghost" size="icon" aria-label="Attachments" title="Attachments are not supported by this chat endpoint" onClick={() => setAttachmentNotice("Use the AI Studio document panel for document uploads. This chat currently accepts text only.")}>
                        <Paperclip />
                    </Button>
                    <div className="flex items-center gap-ui-xs">
                        {speechEnabled && <Button type="button" variant="ghost" size="icon" aria-label="Record voice" disabled={generating} onClick={() => { draft.current = value; void voice.start(); }}><Mic /></Button>}
                        {generating ? (
                            <Button type="button" variant="destructive" size="icon" className="ui-ai-chat-stop" aria-label="Stop response" onClick={onStop}><Square /></Button>
                        ) : (
                            <Button type="submit" size="icon" className="ui-ai-chat-send" aria-label="Send message" disabled={!value.trim()}><ArrowUp /></Button>
                        )}
                    </div>
                </div>
            </div>
            {/* Keep the waveform target mounted; the Record plugin owns its canvas. */}
            <div hidden={!recording}>
                <div className="flex items-center justify-between gap-ui-xs">
                    <span className="flex items-center gap-ui-xs text-body-md" role="status">
                        <span className="ui-ai-chat-record-dot" aria-hidden="true" />
                        {voice.status === "paused" ? "Paused" : voice.status === "requesting" ? "Allow microphone access" : voice.status === "transcribing" ? "Transcribing…" : voice.status === "stopping" ? "Finishing…" : "Recording"}
                    </span>
                    <span className="tabular-nums text-body-sm">{duration(voice.elapsedMs)}</span>
                </div>
                <div ref={voice.waveformRef} className="ui-ai-chat-waveform" aria-hidden="true" />
                <div className="flex items-center justify-center gap-ui-md">
                    <Button type="button" variant="ghost" size="icon" aria-label="Discard recording" onClick={voice.cancel}><Trash2 /></Button>
                    <Button type="button" variant="destructive" size="icon" className="ui-ai-chat-stop" aria-label="Stop and transcribe" disabled={voice.status !== "recording" && voice.status !== "paused"} onClick={voice.stop}>
                        {voice.status === "transcribing" ? <LoaderCircle className="animate-spin" /> : <Square />}
                    </Button>
                    <Button type="button" variant="ghost" size="icon" aria-label={voice.status === "paused" ? "Resume recording" : "Pause recording"} disabled={voice.status !== "recording" && voice.status !== "paused"} onClick={voice.togglePause}>
                        {voice.status === "paused" ? <Play /> : <CirclePause />}
                    </Button>
                </div>
                <p className="text-center text-body-sm text-muted-foreground">Audio is sent to the configured transcription provider when stopped.</p>
            </div>
            {voice.error && <p role="alert" className="text-body-sm text-destructive-deep">{voice.error}</p>}
            {attachmentNotice && <p role="status" className="text-body-sm text-muted-foreground">{attachmentNotice}</p>}
        </form>
    );
}
