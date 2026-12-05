import { useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { FormField } from "@/components/ui/form-field";
import { SectionCard } from "@/components/Section";
import { extractMemoryRelations, type MemoryItem, type MemoryRelationTarget } from "./api";
import type { useMemoryWorkspace } from "./useMemoryWorkspace";

type Workspace = ReturnType<typeof useMemoryWorkspace>;

function ConflictTargetNotice({
    targets,
    onInspect,
}: {
    targets: MemoryRelationTarget[];
    onInspect: (targetId: string) => void;
}) {
    if (targets.length === 0) return null;
    return (
        <div className="flex flex-col gap-1.5 rounded-md border border-border bg-muted/30 p-2.5 text-sm/5">
            <p className="font-medium">Related existing memories</p>
            <p className="text-muted-foreground">
                Inspect a target to update it with a manual correction instead of keeping overlapping facts.
            </p>
            <ul className="flex flex-col gap-1.5">
                {targets.map((target) => (
                    <li
                        key={`${target.relation}:${target.id}`}
                        className="flex flex-wrap items-center justify-between gap-2"
                    >
                        <span className="flex min-w-0 items-center gap-2">
                            <Badge variant={target.relation === "contradicts" ? "destructive" : "outline"}>
                                {target.relation}
                            </Badge>
                            <span className="min-w-0 break-all text-muted-foreground">{target.id}</span>
                        </span>
                        <Button type="button" variant="outline" size="sm" onClick={() => onInspect(target.id)}>
                            Inspect target
                        </Button>
                    </li>
                ))}
            </ul>
        </div>
    );
}

function CorrectionForm({ item, workspace }: { item: MemoryItem; workspace: Workspace }) {
    const [content, setContent] = useState(item.content);
    const [reason, setReason] = useState("");
    const conflicts = extractMemoryRelations(item).targets.filter((target) => target.relation === "contradicts");
    return (
        <SectionCard title="Correct memory" description="Save a new revision with the same scope, privacy and expiry.">
            <ConflictTargetNotice targets={conflicts} onInspect={(id) => workspace.setSelectedId(id)} />
            <form
                className="flex flex-col gap-3"
                onSubmit={(event) => {
                    event.preventDefault();
                    workspace.correctionMutation.mutate({ item, content: content.trim(), reason: reason.trim() });
                }}
            >
                <FormField
                    as="textarea"
                    label="Corrected content"
                    value={content}
                    maxLength={4000}
                    onChange={(event) => setContent(event.target.value)}
                    required
                    rows={3}
                />
                <FormField
                    label="Correction reason"
                    value={reason}
                    maxLength={500}
                    onChange={(event) => setReason(event.target.value)}
                    required
                />
                <Button
                    type="submit"
                    disabled={
                        content.trim().length < 3 || reason.trim().length < 3 || workspace.correctionMutation.isPending
                    }
                >
                    {workspace.correctionMutation.isPending ? "Saving…" : "Save correction"}
                </Button>
            </form>
        </SectionCard>
    );
}

function PendingReview({ item, workspace }: { item: MemoryItem; workspace: Workspace }) {
    const disabled = workspace.reviewMutation.isPending || item.content_available === false;
    const { targets, status } = extractMemoryRelations(item);
    return (
        <SectionCard
            title="Review proposal"
            description="Confirm adds this fact to active memory. Existing memories remain unchanged."
        >
            <p className="text-sm text-muted-foreground">
                Confirmation gives explicit consent to store this fact with the configured provider.
            </p>
            {status === "unknown" && (
                <p className="text-sm text-muted-foreground">
                    Relation check could not run; review existing memories before confirming.
                </p>
            )}
            <ConflictTargetNotice targets={targets} onInspect={(id) => workspace.setSelectedId(id)} />
            <div className="flex flex-wrap gap-2">
                <Button
                    type="button"
                    disabled={disabled}
                    onClick={() => workspace.reviewMutation.mutate({ item, action: "confirm" })}
                >
                    Confirm memory
                </Button>
                <Button
                    type="button"
                    variant="outline"
                    disabled={workspace.reviewMutation.isPending}
                    onClick={() => workspace.reviewMutation.mutate({ item, action: "reject" })}
                >
                    Reject proposal
                </Button>
            </div>
        </SectionCard>
    );
}

export function MemoryReviewPanel({ workspace }: { workspace: Workspace }) {
    const item = workspace.detailQuery.data;
    if (!item) return null;
    if (item.status === "pending_confirmation") return <PendingReview item={item} workspace={workspace} />;
    if (item.status === "active" && item.content_available !== false) {
        return <CorrectionForm key={`${item.id}:${item.metadata.version}`} item={item} workspace={workspace} />;
    }
    if (item.status === "delete_pending") {
        return (
            <p role="status" className="text-sm text-muted-foreground">
                Hidden from recall. Provider deletion is pending; use Forget to retry.
            </p>
        );
    }
    if (item.status === "confirming" || item.status === "approval_uncertain") {
        return (
            <p role="status" className="text-sm text-muted-foreground">
                Approval has not finalized. Refresh to check progress. An uncertain outcome requires reconciliation
                before another write.
            </p>
        );
    }
    return null;
}
