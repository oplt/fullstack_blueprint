import { useState } from "react";
import { Button } from "@/components/ui/button";
import { FormField } from "@/components/ui/form-field";
import { SectionCard } from "@/components/Section";
import type { MemoryItem } from "./api";
import type { useMemoryWorkspace } from "./useMemoryWorkspace";

type Workspace = ReturnType<typeof useMemoryWorkspace>;

function CorrectionForm({ item, workspace }: { item: MemoryItem; workspace: Workspace }) {
    const [content, setContent] = useState(item.content);
    const [reason, setReason] = useState("");
    return (
        <SectionCard title="Correct memory" description="Save a new revision with the same scope, privacy and expiry.">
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
    return (
        <SectionCard
            title="Review proposal"
            description="Confirm adds this fact to active memory. Existing memories remain unchanged."
        >
            <p className="text-sm text-muted-foreground">
                Confirmation gives explicit consent to store this fact with the configured provider.
            </p>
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
