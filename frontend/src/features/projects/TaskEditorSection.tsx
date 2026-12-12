import { Button } from "@/components/ui/button";
import { FormField } from "@/components/ui/form-field";
import { FormGrid } from "@/components/ui/FormGrid";
import { Trash2 } from "lucide-react";
import { useState } from "react";
import {
    Dialog,
    DialogClose,
    DialogContent,
    DialogDescription,
    DialogFooter,
    DialogHeader,
    DialogTitle,
} from "@/components/ui/dialog";
import { ActionBar } from "../../components/PageLayout";
import { QueryErrorAlert } from "../../components/ui/QueryBoundary";
import { SectionCard } from "../../components/Section";
import { formatDateTime } from "@/lib/formatters";
import { getQueryErrorMessage } from "../../lib/queryErrors";
import type { ProjectDetailModel } from "./useProjectDetail";
import { TASK_PRIORITY_OPTIONS, TASK_STATUS_OPTIONS } from "./projectTaskModel";

type TaskEditorSectionProps = {
    model: ProjectDetailModel;
    /** When true, render the form only (drawer provides chrome). */
    embedded?: boolean;
};

function submitLabel(m: ProjectDetailModel): string {
    if (!m.selectedTask) return m.createMutation.isPending ? "Creating..." : "Create task";
    return m.updateMutation.isPending ? "Saving..." : "Save task";
}

function TaskFormActions({ m, onDelete }: { m: ProjectDetailModel; onDelete: () => void }) {
    return (
        <ActionBar align="start">
            <Button variant="default" disabled={m.createMutation.isPending || m.updateMutation.isPending} type="submit">
                {submitLabel(m)}
            </Button>
            {m.selectedTask && (
                <Button variant="destructive" onClick={onDelete} disabled={m.deleteMutation.isPending} type="button">
                    <Trash2 />
                    {m.deleteMutation.isPending ? "Deleting..." : "Delete"}
                </Button>
            )}
        </ActionBar>
    );
}

function AssigneeField({ m }: { m: ProjectDetailModel }) {
    return (
        <>
            <FormField
                label="Assignee"
                as="select"
                {...m.taskForm.register("assignee_id")}
                error={m.usersQuery.isError}
                description={
                    m.usersQuery.isError
                        ? getQueryErrorMessage(m.usersQuery.error, "Failed to load user directory.")
                        : undefined
                }
            >
                <option value="">Unassigned</option>
                {(m.usersQuery.data?.pages.flatMap((page) => page.items) ?? []).map((u) => (
                    <option key={u.user_id} value={u.user_id}>
                        {u.full_name || u.email}
                    </option>
                ))}
            </FormField>
            {m.usersQuery.hasNextPage && (
                <Button
                    type="button"
                    variant="outline"
                    disabled={m.usersQuery.isFetchingNextPage}
                    onClick={() => void m.usersQuery.fetchNextPage()}
                >
                    {m.usersQuery.isFetchingNextPage ? "Loading members..." : "Load more members"}
                </Button>
            )}
            {m.usersQuery.isError && (
                <QueryErrorAlert
                    error={m.usersQuery.error}
                    fallback="Failed to load assignee directory."
                    onRetry={() => void m.usersQuery.refetch()}
                />
            )}
        </>
    );
}

export function TaskEditorSection({ model: m, embedded = false }: TaskEditorSectionProps) {
    const [deleteOpen, setDeleteOpen] = useState(false);
    const form = (
        <form
            onSubmit={m.submit}
            className="flex flex-col gap-4"
            aria-busy={m.createMutation.isPending || m.updateMutation.isPending}
        >
            <FormField
                label="Title"
                {...m.taskForm.register("title")}
                error={Boolean(m.taskForm.formState.errors.title)}
                description={m.taskForm.formState.errors.title?.message}
            />
            <FormField
                label="Description"
                {...m.taskForm.register("description")}
                error={Boolean(m.taskForm.formState.errors.description)}
                description={m.taskForm.formState.errors.description?.message}
                as="textarea"
                rows={4}
            />
            <FormGrid columns="3">
                <FormField label="Status" as="select" {...m.taskForm.register("status")}>
                    {TASK_STATUS_OPTIONS.map((o) => (
                        <option key={o.value} value={o.value}>
                            {o.label}
                        </option>
                    ))}
                </FormField>
                <FormField label="Priority" as="select" {...m.taskForm.register("priority")}>
                    {TASK_PRIORITY_OPTIONS.map((o) => (
                        <option key={o.value} value={o.value}>
                            {o.label}
                        </option>
                    ))}
                </FormField>
                <FormField label="Due date" type="date" {...m.taskForm.register("due_date")} />
            </FormGrid>
            <AssigneeField m={m} />
            {m.selectedTask && (
                <p className="text-xs text-muted-foreground">Updated {formatDateTime(m.selectedTask.updated_at)}</p>
            )}
            {m.taskError && (
                <div role="alert" className="rounded-lg border border-border p-3 text-sm/5">
                    {m.taskError}
                </div>
            )}
            <TaskFormActions m={m} onDelete={() => setDeleteOpen(true)} />
        </form>
    );

    if (embedded) {
        return (
            <>
                {form}
                <DeleteTaskDialog
                    open={deleteOpen}
                    onOpenChange={setDeleteOpen}
                    onConfirm={() => {
                        if (m.selectedTask) m.deleteMutation.mutate({ taskId: m.selectedTask.id });
                        setDeleteOpen(false);
                    }}
                />
            </>
        );
    }

    return (
        <SectionCard
            title={m.selectedTask ? "Edit task" : "Create task"}
            description={
                m.selectedTask
                    ? "Update task details, assignee, due date, or status."
                    : "Add the next task and place it directly into the workflow."
            }
        >
            {form}
            <DeleteTaskDialog
                open={deleteOpen}
                onOpenChange={setDeleteOpen}
                onConfirm={() => {
                    if (m.selectedTask) m.deleteMutation.mutate({ taskId: m.selectedTask.id });
                    setDeleteOpen(false);
                }}
            />
        </SectionCard>
    );
}

function DeleteTaskDialog({
    open,
    onOpenChange,
    onConfirm,
}: {
    open: boolean;
    onOpenChange: (open: boolean) => void;
    onConfirm: () => void;
}) {
    return (
        <Dialog open={open} onOpenChange={onOpenChange}>
            <DialogContent>
                <DialogHeader>
                    <DialogTitle>Delete this task?</DialogTitle>
                    <DialogDescription>This action cannot be undone.</DialogDescription>
                </DialogHeader>
                <DialogFooter>
                    <DialogClose render={<Button variant="outline" type="button" />}>Cancel</DialogClose>
                    <Button variant="destructive" type="button" onClick={onConfirm}>
                        Delete
                    </Button>
                </DialogFooter>
            </DialogContent>
        </Dialog>
    );
}
