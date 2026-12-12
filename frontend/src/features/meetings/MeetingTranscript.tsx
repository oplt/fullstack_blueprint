import { useSearchParams, Link } from "react-router-dom";
import { useEffect, useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Skeleton } from "@/components/ui/skeleton";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";

import { useMeetingTranscript } from "./useMeetingDetail";
import { reviseMeetingTranscript } from "./api";
import { queryKeys } from "@/lib/queryKeys";
import { ApiError } from "@/lib/api";
import type { MeetingTranscript as MeetingTranscriptData } from "./types";

function timestamp(ms: number) {
    const total = Math.floor(ms / 1000);
    return `${String(Math.floor(total / 60)).padStart(2, "0")}:${String(total % 60).padStart(2, "0")}`;
}

function downloadText(text: string, meetingId: string, label: string, version: number) {
    const blob = new Blob([text], { type: "text/plain;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = `meeting-${meetingId.replace(/[^a-zA-Z0-9_-]/g, "_")}-${label}-v${version}.txt`;
    document.body.appendChild(anchor);
    anchor.click();
    anchor.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function TranscriptDownloads({ meetingId, transcript }: { meetingId: string; transcript: MeetingTranscriptData }) {
    const original =
        typeof transcript.raw_text === "string" && typeof transcript.raw_version === "number"
            ? { text: transcript.raw_text, version: transcript.raw_version }
            : null;
    const currentLabel = transcript.corrected ? "corrected" : "current";
    return (
        <div className="flex flex-wrap gap-2">
            <Button
                type="button"
                variant="outline"
                onClick={() =>
                    downloadText(
                        original ? original.text : transcript.canonical_text,
                        meetingId,
                        original ? "raw" : "canonical",
                        original ? original.version : transcript.transcript_version,
                    )
                }
            >
                {original ? "Download raw transcript" : "Download canonical transcript"}
            </Button>
            {original && transcript.transcript_version !== original.version && (
                <Button
                    type="button"
                    variant="outline"
                    onClick={() =>
                        downloadText(transcript.canonical_text, meetingId, currentLabel, transcript.transcript_version)
                    }
                >
                    Download {currentLabel} transcript
                </Button>
            )}
        </div>
    );
}

// eslint-disable-next-line complexity
export function MeetingTranscript({ meetingId, available = true }: { meetingId: string; available?: boolean }) {
    const [params] = useSearchParams();
    const selectedSegment = params.get("segment");
    const transcript = useMeetingTranscript(meetingId, available);
    const queryClient = useQueryClient();
    const [editSnapshot, setEditSnapshot] = useState<Pick<
        MeetingTranscriptData,
        "transcript_version" | "segments"
    > | null>(null);
    const [drafts, setDrafts] = useState<Record<string, string>>({});
    const [editError, setEditError] = useState("");
    const [staleEdit, setStaleEdit] = useState(false);
    const revise = useMutation({
        mutationFn: () => {
            if (!editSnapshot) throw new Error("No transcript revision selected");
            return reviseMeetingTranscript(meetingId, {
                expected_transcript_version: editSnapshot.transcript_version,
                segments: editSnapshot.segments.map((segment) => ({
                    id: segment.id,
                    start_ms: segment.start_ms,
                    end_ms: segment.end_ms,
                    text: drafts[segment.id] ?? segment.text,
                    speaker_id: segment.speaker_id ?? null,
                })),
            });
        },
        onSuccess: async () => {
            setEditSnapshot(null);
            setDrafts({});
            setEditError("");
            setStaleEdit(false);
            await Promise.all([
                queryClient.invalidateQueries({ queryKey: queryKeys.meetings.transcript(meetingId) }),
                queryClient.invalidateQueries({ queryKey: queryKeys.meetings.detail(meetingId) }),
                queryClient.invalidateQueries({ queryKey: queryKeys.meetings.analysis(meetingId) }),
            ]);
        },
        onError: (error) => {
            if (error instanceof ApiError && error.status === 409) {
                void queryClient.invalidateQueries({ queryKey: queryKeys.meetings.transcript(meetingId) });
                setStaleEdit(true);
                setEditError(
                    "The transcript changed while you were editing. Review the latest version, then start a new correction.",
                );
            } else setEditError("The correction could not be saved. Review it and retry.");
        },
    });
    useEffect(() => {
        if (selectedSegment && transcript.data) {
            const element = document.getElementById(`meeting-segment-${selectedSegment}`);
            element?.scrollIntoView?.({ block: "nearest" });
            element?.focus({ preventScroll: true });
        }
    }, [selectedSegment, transcript.data]);
    if (!available) {
        return <p className="text-sm/5 text-muted-foreground">Transcript available after transcription finishes.</p>;
    }
    if (transcript.isPending) return <Skeleton className="h-40 w-full rounded-lg" />;
    if (transcript.isError) {
        return (
            <p role="alert" className="text-sm/5 text-muted-foreground">
                The transcript is not ready or is unavailable.
            </p>
        );
    }
    if (!transcript.data.segments.length) {
        return (
            <div className="flex flex-col gap-2">
                <TranscriptDownloads meetingId={meetingId} transcript={transcript.data} />
                <p className="whitespace-pre-wrap text-sm/6">{transcript.data.canonical_text}</p>
                <p className="text-xs text-muted-foreground">
                    Timestamped segments are unavailable for this transcript.
                </p>
            </div>
        );
    }
    return (
        <div className="flex min-w-0 flex-col gap-2">
            <p className="text-xs text-muted-foreground">
                Canonical transcript revision {transcript.data.transcript_version}
                {transcript.data.edited_transcript_id ? " · free-text note is not canonical" : ""}
            </p>
            <TranscriptDownloads meetingId={meetingId} transcript={transcript.data} />
            {editSnapshot ? (
                <div className="flex flex-col gap-2" aria-label="Correct canonical transcript segments">
                    {editSnapshot.segments.map((segment) => (
                        <label key={segment.id} className="grid gap-1 text-xs/5">
                            <span className="font-medium">
                                {timestamp(segment.start_ms)} ·{" "}
                                {segment.speaker || segment.speaker_id || "Unknown speaker"}
                            </span>
                            <Textarea
                                className="min-h-20"
                                value={drafts[segment.id] ?? segment.text}
                                onChange={(event) => {
                                    const value = event.currentTarget.value;
                                    setDrafts((current) => ({ ...current, [segment.id]: value }));
                                }}
                            />
                        </label>
                    ))}
                    {editError && (
                        <p role="alert" className="text-xs text-destructive-deep">
                            {editError}
                        </p>
                    )}
                    <div className="flex gap-2">
                        <Button
                            type="button"
                            disabled={revise.isPending || staleEdit}
                            onClick={() => void revise.mutate()}
                        >
                            {revise.isPending ? "Saving…" : "Publish correction"}
                        </Button>
                        <Button
                            type="button"
                            variant="outline"
                            onClick={() => {
                                setEditSnapshot(null);
                                setDrafts({});
                                setEditError("");
                                setStaleEdit(false);
                            }}
                        >
                            Cancel
                        </Button>
                    </div>
                </div>
            ) : (
                <Button
                    type="button"
                    variant="outline"
                    onClick={() => {
                        setEditSnapshot({
                            transcript_version: transcript.data.transcript_version,
                            segments: transcript.data.segments.map((segment) => ({ ...segment })),
                        });
                        setDrafts({});
                        setEditError("");
                        setStaleEdit(false);
                    }}
                >
                    Correct transcript
                </Button>
            )}
            <ol className="flex max-h-[36rem] flex-col gap-3 overflow-y-auto pe-1" aria-label="Meeting transcript">
                {transcript.data.segments.map((segment) => (
                    <li
                        id={`meeting-segment-${segment.id}`}
                        tabIndex={-1}
                        key={segment.id}
                        className="grid min-w-0 gap-1 text-sm/6 sm:grid-cols-[6rem_8rem_1fr]"
                    >
                        <Link
                            className="tabular-nums text-xs text-link underline underline-offset-2"
                            to={`?tab=transcript&segment=${encodeURIComponent(segment.id)}&at=${segment.start_ms}`}
                        >
                            {timestamp(segment.start_ms)}
                        </Link>
                        <span className="truncate text-xs font-medium text-muted-foreground">
                            {segment.speaker || segment.speaker_id || "Unknown speaker"}
                        </span>
                        <p className="min-w-0 whitespace-pre-wrap">{segment.text}</p>
                    </li>
                ))}
            </ol>
        </div>
    );
}
