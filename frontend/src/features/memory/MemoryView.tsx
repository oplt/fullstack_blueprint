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
import { useMemoryWorkspace } from "./useMemoryWorkspace";
import { MemoryAuditPanel } from "./MemoryAuditPanel";
import { MemoryDetail } from "./MemoryDetail";
import { MemoryFiltersPanel } from "./MemoryFiltersPanel";
import { MemoryListPanel } from "./MemoryListPanel";

export default function MemoryView() {
    const workspace = useMemoryWorkspace();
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
        deleteMutation,
        pageSize,
    } = workspace;
    const canConfirm = Boolean(confirmDelete) && forgetReason.trim().length >= 3 && !deleteMutation.isPending;

    return (
        <PageShell width="wide">
            <PageHeader title="Memory" description="Search, inspect and manage retained workspace context." />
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
                        history={historyQuery.data?.items ?? []}
                        isHistoryLoading={historyQuery.isLoading}
                        isHistoryError={historyQuery.isError}
                    />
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
                            This permanently removes the memory item and records an audit entry. It cannot be undone.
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
