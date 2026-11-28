import { useState } from "react";
import { MicIcon, SquareIcon } from "lucide-react";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { useAudioRecorder } from "../hooks/useAudioRecorder";
import { useTranscription } from "../hooks/useTranscription";
import { AudioWaveform } from "./AudioWaveform";

type Props = { onTranscript: (text: string) => void; onCancel: () => void };

export function AudioRecorder({ onTranscript, onCancel }: Props) {
    const recorder = useAudioRecorder();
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
            if (!result.text) setError("No speech detected. Try recording again.");
        } catch (cause) {
            if (cause instanceof DOMException && cause.name === "AbortError") return;
            setError(cause instanceof Error ? cause.message : "Transcription failed.");
        }
    }

    return (
        <div className="grid gap-3">
            <AudioWaveform waveformRef={recorder.waveformRef} />
            <p className="text-muted-foreground" role="status">
                {status === "recording" ? "Recording" : status === "requesting" ? "Waiting for microphone" : status === "stopping" ? "Finishing recording" : isPending ? "Transcribing" : status === "recorded" ? "Recording ready" : "Ready"}
                {status === "recording" && <span aria-hidden="true"> · {Math.floor(recorder.elapsedMs / 1000)}s</span>}
            </p>
            {(recorder.error || error) && <Alert variant="destructive"><AlertDescription>{recorder.error || error}</AlertDescription></Alert>}
            {text !== null && <Textarea aria-label="Edit transcription" value={text} onChange={(event) => setText(event.target.value)} />}
            <div className="flex flex-wrap items-center gap-2">
                {status === "recording" ? (
                    <Button type="button" variant="destructive" onClick={recorder.stop}><SquareIcon /> Stop</Button>
                ) : (
                    <Button type="button" variant="outline" disabled={busy} onClick={() => { setText(null); setError(""); void recorder.start(); }}><MicIcon /> {audio ? "Record again" : "Record"}</Button>
                )}
                {audio && text === null && status === "recorded" && <Button type="button" disabled={busy} onClick={() => void submitRecording()}>Transcribe</Button>}
                {text !== null && <Button type="button" disabled={!text.trim() || busy} onClick={() => onTranscript(text.trim())}>Insert text</Button>}
                <Button type="button" variant="ghost" onClick={onCancel}>Cancel</Button>
            </div>
        </div>
    );
}
