import { useMemo, useRef, useState } from "react";

const EXECUTION_REQUEST_PREFIX = "blueprint:meeting-execution:v1";

function executionStorageKey(meetingId: string, signature: string) {
    return `${EXECUTION_REQUEST_PREFIX}:${meetingId}:${signature}`;
}

function readExecutionKey(meetingId: string, signature: string): string | null {
    try {
        return window.localStorage.getItem(executionStorageKey(meetingId, signature));
    } catch {
        return null;
    }
}

function persistExecutionKey(meetingId: string, signature: string, key: string) {
    try {
        window.localStorage.setItem(executionStorageKey(meetingId, signature), key);
    } catch {
        /* storage is an optimization; the in-memory key still works */
    }
}

function clearExecutionKey(meetingId: string, signature: string) {
    try {
        window.localStorage.removeItem(executionStorageKey(meetingId, signature));
    } catch {
        /* ignore unavailable storage */
    }
}
import { CheckCheck, Play, XCircle } from "lucide-react";

import { ApiError } from "@/lib/api";
import { Button } from "@/components/ui/button";

import { MeetingActionCard } from "./MeetingActionCard";
import { MeetingActionEditDialog } from "./MeetingActionEditDialog";
import { MeetingEvidenceDialog } from "./MeetingEvidenceDialog";
import type { MeetingAction, MeetingEvidence } from "./types";
import { useMeetingActions } from "./useMeetingActions";

// eslint-disable-next-line complexity
export function MeetingActionReview({
    meetingId,
    actions,
    unresolvedCommitments = [],
}: {
    meetingId: string;
    actions: MeetingAction[];
    unresolvedCommitments?: { title?: string; status?: string; reason?: string }[];
}) {
    const [selected, setSelected] = useState<Map<string, string>>(() => new Map());
    const [evidence, setEvidence] = useState<{ title: string; items: MeetingEvidence[] } | null>(null);
    const [message, setMessage] = useState("");
    const [editing, setEditing] = useState<MeetingAction | null>(null);
    const [editError, setEditError] = useState("");
    const executionAttempt = useRef<{ signature: string; key: string } | null>(null);
    const { approve, decline, update, execute } = useMeetingActions(meetingId);
    // Selection and eligibility are separate: unresolved proposals can be
    // reviewed/declined, but not approved or executed until resolved.
    const selectable = useMemo(
        () => actions.filter((action) => action.status === "proposed" || action.status === "approved"),
        [actions],
    );
    const selectionKey = (action: MeetingAction) =>
        `${meetingId}:${action.analysis_version}:${action.revision ?? 1}:${action.parameters_hash ?? ""}`;
    const selectedIds = selectable
        .filter((action) => selected.get(action.id) === selectionKey(action))
        .map((action) => action.id);
    const proposedActions = selectable.filter(
        (action) =>
            action.status === "proposed" && action.resolution_status === "resolved" && selectedIds.includes(action.id),
    );
    const declinableSelected = selectedIds.filter(
        (id) =>
            actions.find((action) => action.id === id)?.status !== "executed" &&
            actions.find((action) => action.id === id)?.status !== "executing",
    );
    const busy = approve.isPending || decline.isPending || update.isPending || execute.isPending;
    const currentEditing =
        editing && actions.find((action) => action.id === editing.id && selectionKey(action) === selectionKey(editing));
    const approvedSelected = selectedIds.filter(
        (id) => actions.find((action) => action.id === id)?.status === "approved",
    );

    function toggle(id: string, checked: boolean) {
        setSelected((current) => {
            const next = new Map(current);
            const action = actions.find((item) => item.id === id);
            if (checked && action) next.set(id, selectionKey(action));
            else next.delete(id);
            return next;
        });
    }

    async function approveSelected() {
        if (!proposedActions.length || busy) return;
        setMessage("");
        try {
            await approve.mutateAsync({
                actionIds: proposedActions.map((action) => action.id),
                revisions: Object.fromEntries(proposedActions.map((action) => [action.id, action.revision ?? 1])),
            });
            setMessage("Selected proposals approved. Review the current details before execution.");
        } catch (error) {
            setMessage(
                error instanceof ApiError && error.status === 409
                    ? "A proposal changed. Reload and review its current revision."
                    : "The selected proposals could not be approved.",
            );
        }
    }

    async function declineSelected() {
        if (!declinableSelected.length) return;
        const revisions = Object.fromEntries(
            actions
                .filter((action) => declinableSelected.includes(action.id))
                .map((action) => [action.id, action.revision ?? 1]),
        );
        setMessage("");
        try {
            await decline.mutateAsync({ actionIds: declinableSelected, revisions });
            setSelected(new Map());
            setMessage("Selected proposals were declined.");
        } catch (error) {
            setMessage(
                error instanceof ApiError && error.status === 409
                    ? "A proposal changed. Reload and review its current revision."
                    : "The selected proposals could not be declined.",
            );
        }
    }

    async function executeSelected() {
        if (!approvedSelected.length || busy) return;
        const revisions = Object.fromEntries(
            actions
                .filter((action) => approvedSelected.includes(action.id))
                .map((action) => [action.id, action.revision ?? 1]),
        );
        const signature = JSON.stringify([meetingId, [...approvedSelected].sort(), revisions]);
        if (executionAttempt.current?.signature !== signature) {
            const key = readExecutionKey(meetingId, signature) ?? crypto.randomUUID();
            executionAttempt.current = { signature, key };
            persistExecutionKey(meetingId, signature, key);
        }
        setMessage("");
        try {
            const result = await execute.mutateAsync({
                actionIds: approvedSelected,
                revisions,
                idempotencyKey: executionAttempt.current.key,
            });
            executionAttempt.current = null;
            clearExecutionKey(meetingId, signature);
            setSelected(new Map());
            const outcomes = result.outcomes ?? [];
            const running = outcomes.filter((item) => item.status === "running").length;
            const review = outcomes.filter((item) => item.status === "requires_review").length;
            setMessage(
                `${result.executed.length} executed · ${result.skipped.length} already executed · ${running} in progress · ${review} need review · ${result.failed.length} failed.`,
            );
        } catch (error) {
            // Keep the same request key after an ambiguous 409/network failure so
            // the server can return the durable outcome instead of a duplicate.
            setMessage(
                error instanceof ApiError && error.status === 409
                    ? "The request or proposal changed. Reload and review before execution; the saved request can be safely retried."
                    : "Execution status could not be confirmed. Retry to safely check the same request.",
            );
        }
    }

    if (!actions.length) {
        return <p className="text-sm/5 text-muted-foreground">No action proposals were extracted.</p>;
    }

    return (
        <div className="flex flex-col gap-3">
            {unresolvedCommitments.length ? (
                <section
                    className="rounded-lg border border-warning/40 bg-warning-soft p-3"
                    aria-label="Unresolved meeting commitments"
                >
                    <h3 className="font-semibold">Needs review</h3>
                    <ul className="mt-1 flex flex-col gap-1 text-sm/5">
                        {unresolvedCommitments.map((item, index) => (
                            <li key={`${item.title ?? "commitment"}-${index}`}>
                                <span className="font-medium">{item.title ?? "Unresolved commitment"}</span>
                                {item.status ? <span className="text-muted-foreground"> · {item.status}</span> : null}
                                {item.reason ? <p className="text-xs text-muted-foreground">{item.reason}</p> : null}
                            </li>
                        ))}
                    </ul>
                </section>
            ) : null}
            <div className="flex flex-wrap items-center gap-2">
                <Button
                    type="button"
                    variant="outline"
                    disabled={!proposedActions.length || busy}
                    onClick={() => void approveSelected()}
                >
                    <CheckCheck className="size-4" /> Approve selected
                </Button>
                <Button
                    type="button"
                    variant="outline"
                    disabled={!declinableSelected.length || busy}
                    onClick={() => void declineSelected()}
                >
                    <XCircle className="size-4" /> Decline selected
                </Button>
                <Button
                    type="button"
                    disabled={!approvedSelected.length || busy}
                    onClick={() => void executeSelected()}
                >
                    <Play className="size-4" /> Execute approved
                </Button>
                <span className="text-xs text-muted-foreground">
                    {selectedIds.length} selected · {approvedSelected.length} approved
                </span>
            </div>
            {message ? (
                <p role="status" className="text-sm/5 text-muted-foreground">
                    {message}
                </p>
            ) : null}
            <ul className="flex flex-col gap-2" aria-label="Meeting action proposals">
                {actions.map((action) => (
                    <MeetingActionCard
                        key={action.id}
                        action={action}
                        selected={selectedIds.includes(action.id)}
                        busy={busy}
                        onSelect={(checked) => toggle(action.id, checked)}
                        onEvidence={(title, items) => setEvidence({ title, items })}
                        onEdit={(selected) => {
                            setEditError("");
                            setEditing(selected);
                        }}
                    />
                ))}
            </ul>
            <MeetingEvidenceDialog
                meetingId={meetingId}
                open={evidence !== null}
                onOpenChange={(open) => !open && setEvidence(null)}
                title={evidence?.title ?? ""}
                evidence={evidence?.items ?? []}
            />
            <MeetingActionEditDialog
                key={editing ? selectionKey(editing) : "none"}
                action={currentEditing || null}
                busy={update.isPending}
                error={editError}
                onOpenChange={(open) => !open && setEditing(null)}
                onSave={(payload) => {
                    if (!currentEditing || busy) return;
                    setEditError("");
                    void update
                        .mutateAsync({
                            actionId: currentEditing.id,
                            payload: {
                                ...payload,
                                expected_revision: currentEditing.revision ?? 1,
                            },
                        })
                        .then(() => {
                            setEditing(null);
                            setSelected(new Map());
                            setMessage("Proposal updated. Previous approval was invalidated.");
                        })
                        .catch(() => setEditError("The proposal could not be updated."));
                }}
            />
        </div>
    );
}
