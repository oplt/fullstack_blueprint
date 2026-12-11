import { Link } from "react-router-dom";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";

import type { MeetingEvidence } from "./types";

function timestamp(ms?: number | null) {
    if (ms == null) return "";
    const total = Math.floor(ms / 1000);
    const minutes = Math.floor(total / 60);
    const seconds = total % 60;
    return `${String(minutes).padStart(2, "0")}:${String(seconds).padStart(2, "0")}`;
}

export function MeetingEvidenceDialog({
    open,
    onOpenChange,
    title,
    evidence,
    meetingId,
}: {
    open: boolean;
    onOpenChange: (open: boolean) => void;
    title: string;
    evidence: MeetingEvidence[];
    meetingId?: string;
}) {
    return (
        <Dialog open={open} onOpenChange={onOpenChange}>
            <DialogContent className="max-h-[80vh] overflow-y-auto sm:max-w-2xl">
                <DialogHeader>
                    <DialogTitle>Transcript evidence</DialogTitle>
                    <DialogDescription>{title}</DialogDescription>
                </DialogHeader>
                {evidence.length === 0 ? (
                    <p className="text-sm/5 text-muted-foreground">No transcript evidence is attached.</p>
                ) : (
                    <ol className="flex flex-col gap-3">
                        {evidence.map((item, index) => (
                            <li
                                key={`${item.segment_id ?? "segment"}-${index}`}
                                className="rounded-md border border-border p-2"
                            >
                                <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
                                    <span className="font-medium text-foreground">{item.segment_id ?? "segment"}</span>
                                    {item.speaker ? <span>{item.speaker}</span> : null}
                                    {item.start_ms != null ? <span>{timestamp(item.start_ms)}</span> : null}
                                </div>
                                {meetingId && item.segment_id && (
                                    <Link
                                        className="text-sm/5 text-link underline underline-offset-2"
                                        to={`/meetings/${encodeURIComponent(meetingId)}?tab=transcript&segment=${encodeURIComponent(item.segment_id)}&at=${Math.max(0, item.start_ms ?? 0)}`}
                                        onClick={() => onOpenChange(false)}
                                    >
                                        Open transcript at {timestamp(item.start_ms)}
                                    </Link>
                                )}
                                {item.text ? <p className="mt-1 whitespace-pre-wrap text-sm/5">{item.text}</p> : null}
                            </li>
                        ))}
                    </ol>
                )}
            </DialogContent>
        </Dialog>
    );
}
