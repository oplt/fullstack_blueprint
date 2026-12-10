import { Button } from "@/components/ui/button";
import { ArrowLeft, ClipboardCheck, Calendar, ListChecks, Kanban } from "lucide-react";
import { ROUTES } from "../../app/routes";
import { PageHeader, PageShell } from "../../components/PageLayout";
import { MetricGrid, StatCard, StatCardSkeletonGrid } from "../../components/Metrics";
import { Skeleton } from "../../components/ui/skeleton";
import { getQueryErrorMessage } from "../../lib/queryErrors";
import { ProjectFlowSection } from "./ProjectFlowSection";
import { TaskEditorSection } from "./TaskEditorSection";
import { useProjectDetail } from "./useProjectDetail";
import { ResponsiveDrawer } from "@/components/ui/responsive-drawer";

import { useAssistantResources } from "@/features/ai/workspace/AiAssistantContext";

// eslint-disable-next-line complexity
export default function ProjectDetailPage() {
    const m = useProjectDetail();
    useAssistantResources({ projectId: m.projectQuery.data?.id });

    if (m.projectQuery.isLoading) {
        return (
            <PageShell width="wide">
                <div className="flex flex-col gap-4">
                    <Skeleton className="h-12 w-70" />
                    <Skeleton className="h-7 w-3/5" />
                    <StatCardSkeletonGrid />
                    <div className="h-40 animate-pulse rounded-md bg-muted" />
                </div>
            </PageShell>
        );
    }

    if (!m.projectQuery.data) {
        return (
            <PageShell width="wide">
                <div role="alert" className="rounded-lg border border-border p-3 text-sm/5">
                    {getQueryErrorMessage(m.projectQuery.error, "Project not found.")}
                </div>
            </PageShell>
        );
    }

    const summary = m.summaryQuery.data;
    const flight =
        (summary?.by_status.todo ?? 0) + (summary?.by_status.in_progress ?? 0) + (summary?.by_status.review ?? 0);
    const summaryLoading = m.summaryQuery.isLoading;
    const done = summary?.by_status.done ?? 0;
    const overdue = summary?.overdue ?? 0;

    return (
        <PageShell width="wide">
            <PageHeader
                title={m.projectQuery.data.name}
                description={m.projectQuery.data.description}
                primaryAction={
                    <Button variant="outline" onClick={() => m.navigate(ROUTES.projects)} type="button">
                        <ArrowLeft />
                        Back to projects
                    </Button>
                }
            />
            <MetricGrid>
                <StatCard
                    label="Total tasks"
                    value={summary?.total ?? 0}
                    loading={summaryLoading}
                    icon={<ListChecks />}
                />
                <StatCard label="In flight" value={flight} loading={summaryLoading} icon={<Kanban />} color="warning" />
                <StatCard
                    label="Completed"
                    value={done}
                    loading={summaryLoading}
                    icon={<ClipboardCheck />}
                    color="success"
                />
                <StatCard
                    label="Overdue"
                    value={overdue}
                    loading={summaryLoading}
                    icon={<Calendar />}
                    color={overdue > 0 ? "error" : "secondary"}
                />
            </MetricGrid>

            {(m.projectQuery.error || m.tasksQuery.error) && (
                <div role="alert" className="rounded-lg border border-border p-3 text-sm/5 mb-4">
                    {getQueryErrorMessage(
                        m.projectQuery.error ?? m.tasksQuery.error,
                        "Failed to load project workspace.",
                    )}
                </div>
            )}

            <ProjectFlowSection model={m} onNewTask={m.openNewTask} onSelectTask={m.openTask} />

            <ResponsiveDrawer
                open={m.taskDrawerOpen}
                onOpenChange={m.setTaskDrawerOpen}
                title={m.selectedTask ? "Edit task" : "Create task"}
                description={
                    m.selectedTask
                        ? "Update task details, assignee, due date, or status."
                        : "Add the next task and place it directly into the workflow."
                }
                dirty={m.taskForm.formState.isDirty}
                discardMessage="You have unsaved task changes that will be lost."
            >
                <TaskEditorSection model={m} embedded />
            </ResponsiveDrawer>
        </PageShell>
    );
}
