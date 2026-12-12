import { useRef, useState } from "react";
import { useAuth } from "@/features/identity/authContext";
import { canExecuteAction } from "./actionEligibility";

import {
    readExecutionKey,
    persistExecutionKey,
    clearExecutionKey,
    executionSummary,
    executionFailureMessage,
    hasUncertainOutcome,
} from "./executionRequests";

import { CheckCheck, Play, XCircle } from "lucide-react";

import { ApiError } from "@/lib/api";
import { Button } from "@/components/ui/button";

import { MeetingActionCard } from "./MeetingActionCard";
import { MeetingActionEditDialog } from "./MeetingActionEditDialog";
import { MeetingEvidenceDialog } from "./MeetingEvidenceDialog";
import type { MeetingAction, MeetingEvidence, MeetingParticipant } from "./types";
import { useMeetingActions } from "./useMeetingActions";

// eslint-disable-next-line complexity
export function MeetingActionReview({
    meetingId,
    actions,
    unresolvedCommitments = [],
    participants = [],
    disabled = false,
    transcriptVersion,
}: {
    meetingId: string;
    actions: MeetingAction[];
    participants?: MeetingParticipant[];
    disabled?: boolean;
    transcriptVersion?: number;
    unresolvedCommitments?: { title?: string; status?: string; reason?: string }[];
}) {
    const { currentUser } = useAuth();
    const storageScope = `${currentUser?.id ?? "anonymous"}:${meetingId}`;
    const eligibleActions = actions.filter(
        (action) => !transcriptVersion || action.transcript_version === transcriptVersion,
    );
    const [selected, setSelected] = useState<Map<string, string>>(() => new Map());
    const [evidence, setEvidence] = useState<{ title: string; items: MeetingEvidence[] } | null>(null);
    const [message, setMessage] = useState("");
    const [editing, setEditing] = useState<MeetingAction | null>(null);
    const [editError, setEditError] = useState("");
    const executionAttempt = useRef<{ signature: string; key: string } | null>(null);
    const executionInFlight = useRef(false);
    const { approve, decline, update, execute } = useMeetingActions(meetingId);
    // Selection and eligibility are separate: unresolved proposals can be
    // reviewed/declined, but not approved or executed until resolved.
    const selectable = eligibleActions.filter((action) => action.status === "proposed" || action.status === "approved");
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
    const busy = disabled || approve.isPending || decline.isPending || update.isPending || execute.isPending;
    const currentEditing =
        editing &&
        eligibleActions.find((action) => action.id === editing.id && selectionKey(action) === selectionKey(editing));
    const approvedSelected = selectedIds.filter((id) =>
        eligibleActions.some((action) => action.id === id && canExecuteAction(action)),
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

    async function approveActions(proposals: MeetingAction[]) {
        if (!proposals.length || busy) return;
        setMessage("");
        try {
            await approve.mutateAsync({
                actionIds: proposals.map((action) => action.id),
                revisions: Object.fromEntries(proposals.map((action) => [action.id, action.revision ?? 1])),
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

    async function declineActions(actionIds: string[]) {
        if (!actionIds.length || busy) return;
        const revisions = Object.fromEntries(
            actions
                .filter((action) => actionIds.includes(action.id))
                .map((action) => [action.id, action.revision ?? 1]),
        );
        setMessage("");
        try {
            await decline.mutateAsync({ actionIds, revisions });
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

    async function executeActions(actionIds: string[]) {
        if (!actionIds.length || busy || executionInFlight.current) return;
        const approvedIds = [...new Set(actionIds)].sort();
        if (approvedIds.some((id) => !eligibleActions.some((action) => action.id === id && canExecuteAction(action))))
            return;
        const revisions = Object.fromEntries(
            actions
                .filter((action) => approvedIds.includes(action.id))
                .map((action) => [action.id, action.revision ?? 1]),
        );
        const signature = JSON.stringify([storageScope, approvedIds.map((id) => [id, revisions[id]])]);
        if (executionAttempt.current?.signature !== signature) {
            const key = readExecutionKey(storageScope, signature) ?? crypto.randomUUID();
            executionAttempt.current = { signature, key };
            persistExecutionKey(storageScope, signature, key);
        }
        executionInFlight.current = true;
        setMessage("");
        try {
            const result = await execute.mutateAsync({
                actionIds: approvedIds,
                revisions,
                idempotencyKey: executionAttempt.current.key,
            });
            if (!hasUncertainOutcome(result)) {
                executionAttempt.current = null;
                clearExecutionKey(storageScope, signature);
            }
            setSelected(new Map());
            setMessage(executionSummary(result));
        } catch (error) {
            // Keep the same request key after an ambiguous 409/network failure so
            // the server can return the durable outcome instead of a duplicate.
            setMessage(executionFailureMessage(error));
        } finally {
            executionInFlight.current = false;
        }
    }

    if (!actions.length && !unresolvedCommitments.length) {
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
                    onClick={() => void approveActions(proposedActions)}
                >
                    <CheckCheck className="size-4" /> Approve selected
                </Button>
                <Button
                    type="button"
                    variant="outline"
                    disabled={!declinableSelected.length || busy}
                    onClick={() => void declineActions(declinableSelected)}
                >
                    <XCircle className="size-4" /> Decline selected
                </Button>
                <Button
                    type="button"
                    disabled={!approvedSelected.length || busy}
                    onClick={() => void executeActions(approvedSelected)}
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
                        busy={busy || !eligibleActions.includes(action)}
                        assigneeName={
                            participants.find((participant) => participant.user_id === action.assignee_id)?.display_name
                        }
                        onSelect={(checked) => toggle(action.id, checked)}
                        onExecute={() => void executeActions([action.id])}
                        onDismiss={() => void declineActions([action.id])}
                        onReview={() => {
                            setEditError("");
                            setEditing(action);
                        }}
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
                busy={busy}
                participants={participants}
                error={editError}
                onOpenChange={(open) => !open && setEditing(null)}
                onApprove={() => {
                    if (
                        !currentEditing ||
                        busy ||
                        currentEditing.status !== "proposed" ||
                        currentEditing.resolution_status !== "resolved"
                    )
                        return;
                    void approveActions([currentEditing]);
                    setEditing(null);
                }}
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
