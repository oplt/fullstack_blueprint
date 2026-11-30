import { Button } from "@/components/ui/button";
import { FormField } from "@/components/ui/form-field";
import { FormGrid } from "@/components/ui/FormGrid";
import { Trash2 } from "lucide-react";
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

function TaskFormActions({ m }: { m: ProjectDetailModel }) {
    return (
        <ActionBar align="start">
            <Button
                variant="default"
                onClick={m.submit}
                disabled={m.createMutation.isPending || m.updateMutation.isPending}
                type="button"
            >
                {submitLabel(m)}
            </Button>
            {m.selectedTask && (
                <Button
                    variant="destructive"
                    onClick={() => m.deleteMutation.mutate({ taskId: m.selectedTask!.id })}
                    disabled={m.deleteMutation.isPending}
                    type="button"
                >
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
                {(m.usersQuery.data ?? []).map((u) => (
                    <option key={u.id} value={u.id}>
                        {u.full_name || u.email}
                    </option>
                ))}
            </FormField>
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
    const form = (
        <div className="flex flex-col gap-4">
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
                <div role="alert" className="rounded-lg border border-border p-3 text-sm/5">
                    Created {formatDateTime(m.selectedTask.created_at)}. Last updated{" "}
                    {formatDateTime(m.selectedTask.updated_at)}.
                </div>
            )}
            {m.taskError && (
                <div role="alert" className="rounded-lg border border-border p-3 text-sm/5">
                    {m.taskError}
                </div>
            )}
            <TaskFormActions m={m} />
        </div>
    );

    if (embedded) return form;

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
        </SectionCard>
    );
}
