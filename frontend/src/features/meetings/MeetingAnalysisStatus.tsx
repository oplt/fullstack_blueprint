import { RefreshCw, XCircle } from "lucide-react";

import { Button } from "@/components/ui/button";
import { StatusDot } from "@/components/ui/StatusDot";

import type { MeetingAnalysisRun } from "./types";

// eslint-disable-next-line complexity
export function MeetingAnalysisStatus({
    run,
    busy,
    onRetry,
    onCancel,
}: {
    run: MeetingAnalysisRun | null | undefined;
    busy?: boolean;
    onRetry: () => void;
    onCancel: (runId: string) => void;
}) {
    if (!run) return null;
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
