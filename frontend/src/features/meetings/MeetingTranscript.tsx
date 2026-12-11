import { useSearchParams, Link } from "react-router-dom";
import { useEffect, useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Skeleton } from "@/components/ui/skeleton";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";

import { useMeetingTranscript } from "./useMeetingDetail";
import { reviseMeetingTranscript } from "./api";
import { queryKeys } from "@/lib/queryKeys";

function timestamp(ms: number) {
    const total = Math.floor(ms / 1000);
    return `${String(Math.floor(total / 60)).padStart(2, "0")}:${String(total % 60).padStart(2, "0")}`;
}

export function MeetingTranscript({ meetingId }: { meetingId: string }) {
    const [params] = useSearchParams();
    const selectedSegment = params.get("segment");
    const transcript = useMeetingTranscript(meetingId, true);
    const queryClient = useQueryClient();
    const [editing, setEditing] = useState(false);
    const [drafts, setDrafts] = useState<Record<string, string>>({});
    const [editError, setEditError] = useState("");
    const revise = useMutation({
        mutationFn: () =>
            reviseMeetingTranscript(meetingId, {
                expected_transcript_version: transcript.data?.transcript_version ?? 1,
                segments: (transcript.data?.segments ?? []).map((segment) => ({
                    id: segment.id,
                    start_ms: segment.start_ms,
                    end_ms: segment.end_ms,
                    text: drafts[segment.id] ?? segment.text,
                    speaker_id: segment.speaker_id ?? null,
                })),
            }),
        onSuccess: async () => {
            setEditing(false);
            setEditError("");
            await Promise.all([
                queryClient.invalidateQueries({ queryKey: queryKeys.meetings.transcript(meetingId) }),
                queryClient.invalidateQueries({ queryKey: queryKeys.meetings.detail(meetingId) }),
                queryClient.invalidateQueries({ queryKey: queryKeys.meetings.analysis(meetingId) }),
            ]);
        },
        onError: () => setEditError("The transcript changed or the correction is invalid. Reload and retry."),
    });
    useEffect(() => {
        if (selectedSegment && transcript.data) {
            const element = document.getElementById(`meeting-segment-${selectedSegment}`);
            element?.scrollIntoView?.({ block: "nearest" });
            element?.focus({ preventScroll: true });
        }
    }, [selectedSegment, transcript.data]);
    if (transcript.isPending) return <Skeleton className="h-40 w-full rounded-lg" />;
    if (transcript.isError) {
        return (
            <p role="alert" className="text-sm/5 text-muted-foreground">
                The timestamped transcript is not ready or is unavailable.
            </p>
        );
    }
    if (!transcript.data.segments.length) {
        return <p className="text-sm/5 text-muted-foreground">The canonical transcript contains no segments.</p>;
    }
    return (
        <div className="flex min-w-0 flex-col gap-2">
            <p className="text-xs text-muted-foreground">
                Canonical transcript revision {transcript.data.transcript_version}
                {transcript.data.edited_transcript_id ? " · free-text note is not canonical" : ""}
            </p>
            {editing ? (
                <div className="flex flex-col gap-2" aria-label="Correct canonical transcript segments">
                    {transcript.data.segments.map((segment) => (
                        <label key={segment.id} className="grid gap-1 text-xs/5">
                            <span className="font-medium">
                                {timestamp(segment.start_ms)} ·{" "}
                                {segment.speaker || segment.speaker_id || "Unknown speaker"}
                            </span>
                            <Textarea
                                className="min-h-20"
                                value={drafts[segment.id] ?? segment.text}
                                onChange={(event) =>
                                    setDrafts((current) => ({ ...current, [segment.id]: event.currentTarget.value }))
                                }
                            />
                        </label>
                    ))}
                    {editError && (
                        <p role="alert" className="text-xs text-destructive-deep">
                            {editError}
                        </p>
                    )}
                    <div className="flex gap-2">
                        <Button type="button" disabled={revise.isPending} onClick={() => void revise.mutate()}>
                            {revise.isPending ? "Saving…" : "Publish correction"}
                        </Button>
                        <Button
                            type="button"
                            variant="outline"
                            onClick={() => {
                                setEditing(false);
                                setDrafts({});
                                setEditError("");
                            }}
                        >
                            Cancel
                        </Button>
                    </div>
                </div>
            ) : (
                <Button type="button" variant="outline" onClick={() => setEditing(true)}>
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
