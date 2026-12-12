import { useState } from "react";
import { Mic, Square, AudioLines, ShieldCheck } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { useAuth } from "@/features/identity/authContext";

import { useMeetingRecorder } from "./useMeetingRecorder";

export function MeetingRecorder({ meetingId, recordingId }: { meetingId: string; recordingId: string | null }) {
    const { currentUser } = useAuth();
    return (
        <MeetingRecorderSession
            key={`${meetingId}:${currentUser?.id ?? ""}`}
            meetingId={meetingId}
            recordingId={recordingId}
            userId={currentUser?.id}
        />
    );
}

// eslint-disable-next-line complexity
function MeetingRecorderSession({
    meetingId,
    recordingId,
    userId,
}: {
    meetingId: string;
    recordingId: string | null;
    userId?: string;
}) {
    const [consent, setConsent] = useState(false);
    const {
        waveformRef,
        statusLabel,
        formattedDuration,
        error,
        recording,
        hasReservation,
        busy,
        audioReady,
        recoveries,
        recoveryError,
        recover,
        discardRecovery,
        start,
        stop,
        abort,
        retryUpload,
    } = useMeetingRecorder(meetingId, recordingId, userId);
    return (
        <section className="flex flex-col gap-3 rounded-lg border border-border p-3" aria-label="Meeting recorder">
            <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="flex items-center gap-2 text-sm/5" role="status" aria-live="polite">
                    <AudioLines className="size-4" aria-hidden="true" />
                    {statusLabel}
                </span>
                <span className="tabular-nums text-2xl">{formattedDuration}</span>
            </div>
            <div ref={waveformRef} className="min-h-16 w-full rounded-md bg-muted/30 text-link" aria-hidden="true" />
            <p className="flex items-start gap-2 text-xs/4 text-muted-foreground">
                <ShieldCheck className="mt-0.5 size-3.5 shrink-0" aria-hidden="true" />
                Recording starts only after the meeting owner confirms. Audio is processed under the active organization
                processing policy. The assistant does not participate in the conversation.
            </p>
            <label className="flex items-start gap-2 text-xs/4">
                <Checkbox
                    disabled={recording || busy}
                    checked={consent}
                    onCheckedChange={(value) => setConsent(value === true)}
                />
                <span>I confirm participants were informed and consent to recording and processing.</span>
            </label>
            {error ? (
                <p role="alert" className="text-xs/4 text-destructive-deep">
                    {error}
                </p>
            ) : null}
            {recoveryError ? (
                <p role="status" className="text-xs/4 text-muted-foreground">
                    {recoveryError}
                </p>
            ) : null}
            {recoveries.length ? (
                <div className="flex flex-col gap-2 rounded-md border border-border p-2" role="status">
                    <span className="text-xs/4 text-muted-foreground">Recoverable local recordings</span>
                    {recoveries.map((item) => (
                        <div key={item.id} className="flex flex-wrap items-center justify-between gap-2 text-xs/4">
                            <span>
                                {new Date(item.createdAt).toLocaleString()} · {Math.round(item.elapsedMs / 1000)}s
                            </span>
                            <span className="flex gap-1">
                                <Button
                                    type="button"
                                    size="sm"
                                    variant="secondary"
                                    disabled={busy || recording || !consent || !userId}
                                    onClick={() => void recover(item.id)}
                                >
                                    Recover
                                </Button>
                                <Button
                                    type="button"
                                    size="sm"
                                    variant="ghost"
                                    disabled={busy || recording}
                                    onClick={() => void discardRecovery(item.id)}
                                >
                                    Discard
                                </Button>
                            </span>
                        </div>
                    ))}
                </div>
            ) : null}
            <div className="flex flex-wrap items-center gap-2">
                {recording ? (
                    <Button type="button" variant="destructive" disabled={busy} onClick={stop}>
                        <Square className="size-4" /> Stop meeting
                    </Button>
                ) : (
                    <Button
                        type="button"
                        disabled={busy || audioReady || hasReservation || !consent || !userId}
                        onClick={() => void start()}
                    >
                        <Mic className="size-4" /> {hasReservation ? "Recording already reserved" : "Record meeting"}
                    </Button>
                )}
                {recording || hasReservation ? (
                    <Button type="button" variant="outline" disabled={busy} onClick={() => void abort()}>
                        Cancel recording
                    </Button>
                ) : null}
                {audioReady && !busy ? (
                    <Button type="button" variant="outline" onClick={() => void retryUpload()}>
                        Retry upload
                    </Button>
                ) : null}
            </div>
        </section>
    );
}
