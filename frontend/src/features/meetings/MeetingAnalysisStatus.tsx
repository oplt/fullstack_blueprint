import { RefreshCw, XCircle } from "lucide-react";

import { Button } from "@/components/ui/button";
import { StatusDot } from "@/components/ui/StatusDot";

import type { MeetingAnalysisRun, MeetingProcessing } from "./types";

// eslint-disable-next-line complexity
export function MeetingAnalysisStatus({
    run,
    processing,
    discoveryDelayed = false,
    busy,
    onRefresh,
    onRetry,
    onCancel,
}: {
    run: MeetingAnalysisRun | null | undefined;
    processing: MeetingProcessing;
    discoveryDelayed?: boolean;
    busy?: boolean;
    onRefresh: () => void;
    onRetry: () => void;
    onCancel: (runId: string) => void;
}) {
    if (!run) {
        if (processing.stage === "scheduled" || processing.stage === "recording") return null;
        const label = {
            queued: "Transcription is queued.",
            transcribing: "Transcription is in progress.",
            transcript_ready: processing.analysis_expected
                ? "Transcript ready. Waiting for analysis to start."
                : "Transcript ready. Analysis has not been started.",
            analyzing: "Analysis is in progress.",
            completed: "Analysis completed.",
            failed: processing.transcript_available
                ? "Analysis failed. The transcript is available."
                : "Transcription failed.",
            no_speech: "No speech was detected in this recording.",
            cancelled: "Processing was cancelled.",
        }[processing.stage];
        return (
            <section
                className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-border p-2"
                aria-live="polite"
            >
                <span className="text-sm/5">{label}</span>
                {discoveryDelayed ? (
                    <span className="flex items-center gap-2">
                        <span className="text-xs/4 text-muted-foreground">
                            Analysis is delayed. The job may still be active.
                        </span>
                        <Button type="button" size="sm" variant="outline" onClick={onRefresh}>
                            <RefreshCw className="size-3.5" /> Refresh
                        </Button>
                    </span>
                ) : null}
            </section>
        );
    }
    const active = run.status === "queued" || run.status === "running" || run.status === "retry";
    return (
        <section
            className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-border p-2"
            aria-live="polite"
        >
            <span className="flex min-w-0 items-center gap-2 text-sm/5">
                <StatusDot tone={run.status === "failed" ? "danger" : active ? "generating" : "success"} />
                <span className="min-w-0 truncate">
                    Analysis: <span className="font-medium">{run.status}</span>
                    {run.stage && run.stage !== run.status ? ` · ${run.stage}` : ""}
                </span>
                {run.total_chunks > 0 ? (
                    <span className="text-xs text-muted-foreground tabular-nums">
                        {run.completed_chunks}/{run.total_chunks} chunks
                    </span>
                ) : null}
            </span>
            <span className="flex items-center gap-1">
                <Button type="button" size="sm" variant="outline" disabled={busy || active} onClick={onRetry}>
                    <RefreshCw className="size-3.5" /> Reanalyze
                </Button>
                {active ? (
                    <Button type="button" size="sm" variant="ghost" disabled={busy} onClick={() => onCancel(run.id)}>
                        <XCircle className="size-3.5" /> Cancel
                    </Button>
                ) : null}
            </span>
            {run.error_message ? (
                <p role="status" className="w-full text-xs/4 text-muted-foreground">
                    {run.error_message}
                </p>
            ) : null}
        </section>
    );
}
