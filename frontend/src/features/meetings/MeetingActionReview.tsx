import { useMemo, useRef, useState } from "react";
import { CheckCheck, Play, XCircle } from "lucide-react";

import { ApiError } from "@/lib/api";
import { Button } from "@/components/ui/button";

import { MeetingActionCard } from "./MeetingActionCard";
import { MeetingActionEditDialog } from "./MeetingActionEditDialog";
import { MeetingEvidenceDialog } from "./MeetingEvidenceDialog";
import type { MeetingAction, MeetingEvidence } from "./types";
import { useMeetingActions } from "./useMeetingActions";

// eslint-disable-next-line complexity
export function MeetingActionReview({ meetingId, actions }: { meetingId: string; actions: MeetingAction[] }) {
    const [selected, setSelected] = useState<Map<string, string>>(() => new Map());
    const [evidence, setEvidence] = useState<{ title: string; items: MeetingEvidence[] } | null>(null);
    const [message, setMessage] = useState("");
    const [editing, setEditing] = useState<MeetingAction | null>(null);
    const [editError, setEditError] = useState("");
    const executionAttempt = useRef<{ signature: string; key: string } | null>(null);
    const { approve, decline, update, execute } = useMeetingActions(meetingId);
    const selectable = useMemo(
        () => actions.filter((action) => action.resolution_status === "resolved" && (action.status === "proposed" || action.status === "approved")),
        [actions],
    );
    const selectionKey = (action: MeetingAction) => `${meetingId}:${action.analysis_version}:${action.revision ?? 1}:${action.parameters_hash ?? ""}`;
    const selectedIds = selectable.filter((action) => selected.get(action.id) === selectionKey(action)).map((action) => action.id);
    const proposedActions = selectable.filter((action) => action.status === "proposed" && selectedIds.includes(action.id));
    const busy = approve.isPending || decline.isPending || update.isPending || execute.isPending;
    const currentEditing = editing && actions.find((action) => action.id === editing.id && selectionKey(action) === selectionKey(editing));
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
            await approve.mutateAsync({ actionIds: proposedActions.map((action) => action.id), revisions: Object.fromEntries(proposedActions.map((action) => [action.id, action.revision ?? 1])) });
            setMessage("Selected proposals approved. Review the current details before execution.");
        } catch (error) {
            setMessage(error instanceof ApiError && error.status === 409 ? "A proposal changed. Reload and review its current revision." : "The selected proposals could not be approved.");
        }
    }

    async function declineSelected() {
        if (!selectedIds.length) return;
        setMessage("");
        try {
            await decline.mutateAsync(selectedIds);
            setSelected(new Map());
            setMessage("Selected proposals were declined.");
        } catch {
            setMessage("The selected proposals could not be declined.");
        }
    }

    async function executeSelected() {
        if (!approvedSelected.length || busy) return;
        const revisions = Object.fromEntries(actions.filter((action) => approvedSelected.includes(action.id)).map((action) => [action.id, action.revision ?? 1]));
        const signature = JSON.stringify([meetingId, [...approvedSelected].sort(), revisions]);
        if (executionAttempt.current?.signature !== signature) {
            executionAttempt.current = { signature, key: crypto.randomUUID() };
        }
        setMessage("");
        try {
            const result = await execute.mutateAsync({ actionIds: approvedSelected, revisions, idempotencyKey: executionAttempt.current.key });
            executionAttempt.current = null;
            setSelected(new Map());
            setMessage(`${result.executed.length} executed · ${result.skipped.length} already executed · ${result.failed.length} failed. Review current action status before retrying.`);
        } catch (error) {
            if (error instanceof ApiError && error.status === 409) executionAttempt.current = null;
            setMessage(error instanceof ApiError && error.status === 409 ? "The request or proposal changed. Reload and review before execution." : "Execution status could not be confirmed. Retry to safely check the same request.");
        }
    }

    if (!actions.length) {
        return <p className="text-sm/5 text-muted-foreground">No action proposals were extracted.</p>;
    }

    return (
        <div className="flex flex-col gap-3">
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
                    disabled={!selectedIds.length || busy}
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
                        .mutateAsync({ actionId: currentEditing.id, payload })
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
