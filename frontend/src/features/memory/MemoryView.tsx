import {
    AlertDialog,
    AlertDialogClose,
    AlertDialogContent,
    AlertDialogDescription,
    AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { FormField } from "@/components/ui/form-field";
import { PageHeader, PageShell } from "@/components/PageLayout";
import { useAuth } from "../identity/useAuth";
import { useMemoryWorkspace } from "./useMemoryWorkspace";
import { MemoryAuditPanel } from "./MemoryAuditPanel";
import { MemoryDetail } from "./MemoryDetail";
import { MemoryFiltersPanel } from "./MemoryFiltersPanel";
import { MemoryListPanel } from "./MemoryListPanel";
import { MemoryReviewPanel } from "./MemoryReviewPanel";

export default function MemoryView() {
    const actorId = useAuth().currentUser?.id ?? "";
    return <MemoryWorkspace key={actorId} actorId={actorId} />;
}

function MemoryWorkspace({ actorId }: { actorId: string }) {
    const workspace = useMemoryWorkspace(actorId);
    const {
        confirmDelete,
        setConfirmDelete,
        forgetReason,
        setForgetReason,
        auditOffset,
        setAuditOffset,
        auditOpen,
        setAuditOpen,
        detailQuery,
        auditQuery,
        historyQuery,
        versionsQuery,
        deleteMutation,
        pageSize,
    } = workspace;
    const canConfirm = Boolean(confirmDelete) && forgetReason.trim().length >= 3 && !deleteMutation.isPending;

    return (
        <PageShell width="wide">
            <PageHeader
                title="Memory"
                description="Search, inspect and manage retained workspace context."
                secondaryActions={
                    <Button
                        type="button"
                        variant="outline"
                        disabled={workspace.exportMutation.isPending}
                        onClick={() => workspace.exportMutation.mutate()}
                    >
                        {workspace.exportMutation.isPending ? "Exporting…" : "Export owned records"}
                    </Button>
                }
            />
            <MemoryFiltersPanel workspace={workspace} />
            <div className="grid min-w-0 gap-4 lg:grid-cols-[minmax(0,2fr)_minmax(18rem,1fr)]">
                <MemoryListPanel workspace={workspace} />
                <div className="flex min-w-0 flex-col gap-4">
                    <MemoryDetail
                        item={detailQuery.data ?? null}
                        isLoading={detailQuery.isLoading}
                        isError={detailQuery.isError}
                        error={detailQuery.error}
                        onRetry={() => void detailQuery.refetch()}
                        onForget={() => {
                            if (detailQuery.data) setConfirmDelete(detailQuery.data);
                        }}
                        onSelectMemory={(memoryId) => workspace.setSelectedId(memoryId)}
                        history={historyQuery.data?.items ?? []}
                        isHistoryLoading={historyQuery.isLoading}
                        isHistoryError={historyQuery.isError}
                        versions={versionsQuery.data ?? []}
                        isVersionsLoading={versionsQuery.isLoading}
                        isVersionsError={versionsQuery.isError}
                    />
                    <MemoryReviewPanel workspace={workspace} />
                    <MemoryAuditPanel
                        isOpen={auditOpen}
                        onOpenChange={setAuditOpen}
                        query={auditQuery}
                        offset={auditOffset}
                        pageSize={pageSize}
                        onPageChange={(page) => setAuditOffset(page * pageSize)}
                    />
                </div>
            </div>

            <AlertDialog open={Boolean(confirmDelete)} onOpenChange={(open) => !open && setConfirmDelete(null)}>
                <AlertDialogContent>
                    <div className="flex flex-col gap-2">
                        <AlertDialogTitle>Forget this memory?</AlertDialogTitle>
                        <AlertDialogDescription>
                            This hides the memory immediately. Provider deletion may remain pending while the service is
                            unavailable.
                        </AlertDialogDescription>
                    </div>
                    {confirmDelete && (
                        <p className="line-clamp-3 rounded-md border border-border bg-muted/20 p-3 text-sm/5">
                            {confirmDelete.content}
                        </p>
                    )}
                    <FormField
                        as="textarea"
                        label="Reason"
                        maxLength={500}
                        value={forgetReason}
                        onChange={(event) => setForgetReason(event.target.value)}
                        required
                        rows={3}
                        description="Required for the forget audit trail (at least 3 characters)."
                    />
                    <div className="flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
                        <AlertDialogClose render={<Button variant="outline" type="button" />}>Cancel</AlertDialogClose>
                        <Button
                            variant="destructive"
                            type="button"
                            disabled={!canConfirm}
                            onClick={() => {
                                if (confirmDelete) deleteMutation.mutate({ item: confirmDelete, reason: forgetReason });
                            }}
                        >
                            {deleteMutation.isPending ? "Forgetting…" : "Forget memory"}
                        </Button>
                    </div>
                </AlertDialogContent>
            </AlertDialog>
        </PageShell>
    );
}
