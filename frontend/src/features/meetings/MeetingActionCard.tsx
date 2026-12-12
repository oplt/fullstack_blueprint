import { CalendarClock, FileText, Pencil, UserRound } from "lucide-react";

import { approvalExpired, canExecuteAction } from "./actionEligibility";

import { projectPath } from "@/lib/routePaths";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";

import type { MeetingAction, MeetingEvidence } from "./types";

const TONE: Record<string, "outline" | "success" | "warning" | "information"> = {
    proposed: "outline",
    approved: "information",
    executing: "warning",
    executed: "success",
    failed: "warning",
    superseded: "warning",
    declined: "warning",
};

// eslint-disable-next-line complexity
export function MeetingActionCard({
    action,
    assigneeName,
    selected,
    onSelect,
    onEvidence,
    onEdit,
    onReview,
    onExecute,
    onDismiss,
    busy,
}: {
    action: MeetingAction;
    assigneeName?: string;
    busy?: boolean;
    selected: boolean;
    onSelect: (selected: boolean) => void;
    onEvidence: (title: string, evidence: MeetingEvidence[]) => void;
    onEdit: (action: MeetingAction) => void;
    onReview: () => void;
    onExecute: () => void;
    onDismiss: () => void;
}) {
    const evidence = (action.evidence_json ?? []).filter(
        (item): item is MeetingEvidence => Boolean(item) && typeof item === "object",
    );
    const parameters = Object.entries(action.parameters_json ?? {});
    const canEdit = action.status === "proposed" || action.status === "approved";
    // Selection is also used for decline; approval/execution enforce resolved.
    const canSelect = canEdit;
    const isTask = action.action_type === "task.create";
    return (
        <li className="rounded-lg border border-border p-3">
            <div className="flex min-w-0 items-start gap-2">
                {canSelect ? (
                    <Checkbox
                        disabled={busy}
                        checked={selected}
                        onCheckedChange={(value) => onSelect(value === true)}
                        aria-label={`Select ${action.title}`}
                    />
                ) : (
                    <span className="size-4 shrink-0" />
                )}
                <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                        <Badge variant={TONE[action.status] ?? "outline"}>{action.status}</Badge>
                        <h3 className="min-w-0 text-sm/5 font-semibold">{action.title}</h3>
                    </div>
                    {action.description ? (
                        <p className="mt-1 whitespace-pre-wrap text-sm/5 text-muted-foreground">{action.description}</p>
                    ) : null}
                    <div className="mt-2 flex flex-wrap items-center gap-3 text-xs/4 text-muted-foreground">
                        <span className="flex items-center gap-1">
                            <UserRound className="size-3.5" aria-hidden="true" />
                            {assigneeName ?? (action.assignee_id ? "Assigned participant" : "Unresolved assignee")}
                        </span>
                        <span className="flex items-center gap-1">
                            <CalendarClock className="size-3.5" aria-hidden="true" />
                            {action.due_date ?? "No deadline"}
                        </span>
                        <span>Priority: {action.priority}</span>
                        {!isTask && <span>Operation: {action.action_type}</span>}
                        {action.resolution_status === "needs_review" ? (
                            <Badge variant="warning">Needs review</Badge>
                        ) : null}
                        {isTask &&
                        action.status === "executed" &&
                        action.execution_ref &&
                        typeof action.parameters_json?.project_id === "string" ? (
                            <a className="text-link underline" href={projectPath(action.parameters_json.project_id)}>
                                View project tasks
                            </a>
                        ) : null}
                    </div>
                    {action.status === "approved" && approvalExpired(action) ? (
                        <p className="mt-2 text-sm/5 text-muted-foreground">
                            Approval expired. Edit and save the proposal, then approve it again.
                        </p>
                    ) : null}
                    {parameters.length ? (
                        <details className="mt-2 text-xs/4">
                            <summary className="cursor-pointer text-muted-foreground">Technical details</summary>
                            <dl className="mt-2 grid grid-cols-[minmax(6rem,auto)_1fr] gap-x-2 gap-y-1">
                                {parameters.map(([key, value]) => (
                                    <div key={key} className="contents">
                                        <dt className="font-medium">{key}</dt>
                                        <dd className="min-w-0 overflow-wrap-anywhere text-muted-foreground">
                                            {typeof value === "string" ? value : JSON.stringify(value)}
                                        </dd>
                                    </div>
                                ))}
                            </dl>
                        </details>
                    ) : null}
                </div>
                <div className="flex shrink-0 flex-wrap items-center justify-end gap-1">
                    {isTask && action.status === "proposed" ? (
                        <>
                            <Button type="button" size="sm" variant="outline" disabled={busy} onClick={onReview}>
                                Review task
                            </Button>
                            <Button type="button" size="sm" variant="ghost" disabled={busy} onClick={onDismiss}>
                                Dismiss
                            </Button>
                        </>
                    ) : null}
                    {isTask && action.status === "approved" ? (
                        <Button
                            type="button"
                            size="sm"
                            disabled={busy || !canExecuteAction(action)}
                            onClick={onExecute}
                        >
                            Add task
                        </Button>
                    ) : null}
                    {canEdit ? (
                        <Button type="button" size="sm" variant="ghost" disabled={busy} onClick={() => onEdit(action)}>
                            <Pencil className="size-3.5" /> Edit
                        </Button>
                    ) : null}
                    {evidence.length ? (
                        <Button
                            type="button"
                            size="sm"
                            variant="ghost"
                            onClick={() => onEvidence(action.title, evidence)}
                        >
                            <FileText className="size-3.5" /> Evidence
                        </Button>
                    ) : null}
                </div>
            </div>
        </li>
    );
}
