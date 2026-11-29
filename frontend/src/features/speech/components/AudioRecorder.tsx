import { useState } from "react";
import { useTranslation } from "react-i18next";
import { MicIcon, PauseIcon, PlayIcon, SquareIcon } from "lucide-react";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { isAbortError, transcriptionErrorMessage } from "@/shared/speech/api";
import type { SpeechLimits, SpeechStatus } from "@/shared/speech/types";
import { useAudioRecorder } from "@/shared/speech/useAudioRecorder";
import { useTranscription } from "@/shared/speech/useTranscription";
import { AudioWaveform } from "./AudioWaveform";

type Props = {
    onTranscript: (text: string) => void;
    onCancel: () => void;
    limits?: SpeechLimits;
};
type Translate = (key: string, options?: { defaultValue?: string }) => string;

function statusLabel(status: SpeechStatus, isPending: boolean, translate: Translate) {
    switch (status) {
        case "requesting":
            return translate("speech.waitingForMicrophone", { defaultValue: "Waiting for microphone" });
        case "recording":
            return translate("speech.recording", { defaultValue: "Recording" });
        case "paused":
            return translate("speech.paused", { defaultValue: "Paused" });
        case "stopping":
            return translate("speech.stopping", { defaultValue: "Finishing recording" });
        case "recorded":
            return isPending
                ? translate("speech.transcribing", { defaultValue: "Transcribing…" })
                : translate("speech.recordingReady", { defaultValue: "Recording ready" });
        default:
            return isPending
                ? translate("speech.transcribing", { defaultValue: "Transcribing…" })
                : translate("speech.ready", { defaultValue: "Ready" });
    }
}

function RecorderControls({
    status,
    audio,
    hasText,
    busy,
    translate,
    onRecordAgain,
    onStop,
    onPause,
    onResume,
    onSubmit,
    onInsert,
    onCancel,
}: {
    status: SpeechStatus;
    audio: Blob | null;
    hasText: boolean;
    busy: boolean;
    translate: Translate;
    onRecordAgain: () => void;
    onStop: () => void;
    onPause: () => void;
    onResume: () => void;
    onSubmit: () => void;
    onInsert: () => void;
    onCancel: () => void;
}) {
    const isActive = status === "recording" || status === "paused";
    return (
        <div className="flex flex-wrap items-center gap-ui-xs">
            {isActive ? (
                <Button type="button" variant="destructive" onClick={onStop}>
                    <SquareIcon /> {translate("speech.stopRecording", { defaultValue: "Stop recording" })}
                </Button>
            ) : (
                <Button type="button" variant="outline" disabled={busy} onClick={onRecordAgain}>
                    <MicIcon />{" "}
                    {audio
                        ? translate("speech.recordAgain", { defaultValue: "Record again" })
                        : translate("speech.record", { defaultValue: "Record" })}
                </Button>
            )}
            {status === "recording" && (
                <Button
                    type="button"
                    variant="outline"
                    aria-label={translate("speech.pause", { defaultValue: "Pause recording" })}
                    onClick={onPause}
                >
                    <PauseIcon />
                </Button>
            )}
            {status === "paused" && (
                <Button
                    type="button"
                    variant="outline"
                    aria-label={translate("speech.resume", { defaultValue: "Resume recording" })}
                    onClick={onResume}
                >
                    <PlayIcon />
                </Button>
            )}
            {audio && !hasText && status === "recorded" && (
                <Button type="button" disabled={busy} onClick={onSubmit}>
                    {translate("speech.transcribe", { defaultValue: "Transcribe" })}
                </Button>
            )}
            {hasText && (
                <Button type="button" disabled={busy} onClick={onInsert}>
                    {translate("speech.insert", { defaultValue: "Insert text" })}
                </Button>
            )}
            <Button type="button" variant="ghost" onClick={onCancel}>
                {translate("speech.cancel", { defaultValue: "Cancel" })}
            </Button>
        </div>
    );
}

export function AudioRecorder({ onTranscript, onCancel, limits }: Props) {
    const { t } = useTranslation();
    const translate = t as unknown as Translate;
    const recorder = useAudioRecorder(limits);
    const { transcribe, isPending } = useTranscription();
    const [text, setText] = useState<string | null>(null);
    const [error, setError] = useState("");
    const { status, audio } = recorder;
    const busy = status === "requesting" || status === "stopping" || isPending;

    async function submitRecording() {
        if (!audio) return;
        setError("");
        try {
            const result = await transcribe(audio);
            setText(result.text);
            if (!result.text) {
                setError(translate("speech.noSpeech", { defaultValue: "No speech detected. Try recording again." }));
            }
        } catch (cause) {
            if (isAbortError(cause)) return;
            setError(transcriptionErrorMessage(cause, translate));
        }
    }

    function recordAgain() {
        setText(null);
        setError("");
        recorder.reset();
        void recorder.start();
    }

    return (
        <div className="grid gap-ui-sm">
            <AudioWaveform waveformRef={recorder.waveformRef} />
            <p className="text-muted-foreground" role="status">
                {statusLabel(status, isPending, translate)}
                {status === "recording" && <span aria-hidden="true"> · {Math.floor(recorder.elapsedMs / 1000)}s</span>}
            </p>
            {(recorder.error || error) && (
                <Alert variant="destructive">
                    <AlertDescription>{recorder.error || error}</AlertDescription>
                </Alert>
            )}
            {text !== null && (
                <Textarea
                    aria-label={translate("speech.editTranscript", { defaultValue: "Edit transcription" })}
                    value={text}
                    onChange={(event) => setText(event.currentTarget.value)}
                />
            )}
            <RecorderControls
                status={status}
                audio={audio}
                hasText={text !== null}
                busy={busy}
                translate={translate}
                onRecordAgain={recordAgain}
                onStop={recorder.stop}
                onPause={recorder.pause}
                onResume={recorder.resume}
                onSubmit={() => void submitRecording()}
                onInsert={() => {
                    if (text !== null && text.trim()) onTranscript(text.trim());
                }}
                onCancel={onCancel}
            />
        </div>
    );
}
