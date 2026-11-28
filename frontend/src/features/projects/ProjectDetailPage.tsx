import { Button } from "@/components/ui/button";
import {
    ArrowLeft,
    ClipboardCheck,
    Calendar,
    ListChecks,
    Kanban,
} from "lucide-react";
import { ROUTES } from "../../app/routes";
import { PageShell } from "../../components/PageLayout";
import { MetricGrid, StatCard, StatCardSkeletonGrid } from "../../components/Metrics";
import { Skeleton } from "../../components/ui/skeleton";
import { getQueryErrorMessage } from "../../lib/queryErrors";
import { ProjectFlowSection } from "./ProjectFlowSection";
import { TaskEditorSection } from "./TaskEditorSection";
import { useProjectDetail } from "./useProjectDetail";
import { ResponsiveDrawer } from "@/components/ui/responsive-drawer";

export default function ProjectDetailPage() {
    const m = useProjectDetail();

    if (m.projectQuery.isLoading) {
        return (
            <PageShell width="wide">
                <div className="flex flex-col gap-ui-md">
                    <Skeleton className="h-12 w-70" />
                    <Skeleton className="h-7 w-3/5" />
                    <StatCardSkeletonGrid />
                    <div className="animate-pulse rounded-md bg-muted rounded-md" />
                </div>
            </PageShell>
        );
    }

    if (!m.projectQuery.data) {
        return (
            <PageShell width="wide">
                <div role="alert" className="rounded-lg border border-border p-ui-sm text-body-md">
                    {getQueryErrorMessage(m.projectQuery.error, "Project not found.")}
                </div>
            </PageShell>
        );
    }

    const done = m.orderedTasks.filter((task) => task.status === "done").length;
    const flight = m.orderedTasks.filter((task) =>
        ["todo", "in_progress", "review"].includes(task.status)
    ).length;
    const overdue = m.orderedTasks.filter(
        (task) =>
            task.status !== "done" &&
            task.due_date &&
            new Date(`${task.due_date}T23:59:59`) < new Date()
    ).length;

    return (
        <PageShell width="wide">
            <div className="flex flex-row gap-ui-xs mb-ui-md" >
                <Button
                    variant="outline"
                    onClick={() => m.navigate(ROUTES.projects)}
                    type="button"
                ><ArrowLeft />Back to projects
                                    </Button>
            </div>

            <h1 className="mb-ui-xs" >
                {m.projectQuery.data.name}
            </h1>
            {m.projectQuery.data.description && (
                <span  className="text-muted-foreground mb-ui-md">
                    {m.projectQuery.data.description}
                </span>
            )}
            <MetricGrid>
                <StatCard
                    label="Total tasks"
                    value={m.orderedTasks.length}
                    description="All tracked work items inside this project"
                    icon={<ListChecks />}
                />
                <StatCard
                    label="In flight"
                    value={flight}
                    description="Tasks currently being worked, reviewed, or queued next"
                    icon={<Kanban />}
                    color="warning"
                />
                <StatCard
                    label="Completed"
                    value={done}
                    description="Tasks already moved to done"
                    icon={<ClipboardCheck />}
                    color="success"
                />
                <StatCard
                    label="Overdue"
                    value={overdue}
                    description="Open tasks with a due date already behind today"
                    icon={<Calendar />}
                    color={overdue > 0 ? "error" : "secondary"}
                />
            </MetricGrid>

            {(m.projectQuery.error || m.tasksQuery.error) && (
                <div
                    role="alert"
                    className="rounded-lg border border-border p-ui-sm text-body-md mb-ui-md">
                    {getQueryErrorMessage(
                        m.projectQuery.error ?? m.tasksQuery.error,
                        "Failed to load project workspace."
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
