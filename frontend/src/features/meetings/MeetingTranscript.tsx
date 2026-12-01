import { useSearchParams, Link } from "react-router-dom";
import { useEffect } from "react";
import { Skeleton } from "@/components/ui/skeleton";

import { useMeetingTranscript } from "./useMeetingDetail";

function timestamp(ms: number) {
    const total = Math.floor(ms / 1000);
    return `${String(Math.floor(total / 60)).padStart(2, "0")}:${String(total % 60).padStart(2, "0")}`;
}

export function MeetingTranscript({ meetingId }: { meetingId: string }) {
    const [params] = useSearchParams();
    const selectedSegment = params.get("segment");
    const transcript = useMeetingTranscript(meetingId, true);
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
        <ol className="flex max-h-[36rem] flex-col gap-3 overflow-y-auto pe-1" aria-label="Meeting transcript">
            {transcript.data.segments.map((segment) => (
                <li id={`meeting-segment-${segment.id}`} tabIndex={-1} key={segment.id} className="grid min-w-0 gap-1 text-sm/6 sm:grid-cols-[6rem_8rem_1fr]">
                    <Link className="tabular-nums text-xs text-link underline underline-offset-2" to={`?tab=transcript&segment=${encodeURIComponent(segment.id)}&at=${segment.start_ms}`}>{timestamp(segment.start_ms)}</Link>
                    <span className="truncate text-xs font-medium text-muted-foreground">
                        {segment.speaker || segment.speaker_id || "Unknown speaker"}
                    </span>
                    <p className="min-w-0 whitespace-pre-wrap">{segment.text}</p>
                </li>
            ))}
        </ol>
    );
}
