import { notify } from "../../lib/notify";
import { useMemo, useState } from "react";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate, useParams } from "react-router-dom";
import {
    createProjectTask,
    deleteProjectTask,
    getProject,
    listProjectTasks,
    moveProjectTask,
    updateProjectTask,
    type ProjectTask,
    type ProjectTaskStatus,
} from "@/features/projects/api";
import type { Paginated } from "@/lib/api";
import { listUserDirectory } from "@/features/identity/usersApi";
import { queryKeys } from "../../lib/queryKeys";
import { QUERY_STALE_TIMES } from "../../lib/queryTiming";
import { getQueryErrorMessage } from "../../lib/queryErrors";
import {
    EMPTY_TASK_DRAFT,
    moveTaskInList,
    projectTaskSchema,
    sortTasks,
    taskToDraft,
    type TaskDraft,
    type TaskView,
} from "./projectTaskModel";

function createPayload(draft: TaskDraft) {
    return {
        title: draft.title.trim(),
        description: draft.description.trim() || undefined,
        status: draft.status,
        priority: draft.priority,
        due_date: draft.due_date || null,
        assignee_id: draft.assignee_id || null,
    };
}

function updatePayload(draft: TaskDraft) {
    return {
        title: draft.title.trim(),
        description: draft.description.trim() || null,
        status: draft.status,
        priority: draft.priority,
        due_date: draft.due_date || null,
        assignee_id: draft.assignee_id || null,
    };
}

function tasksPage(items: ProjectTask[], current?: Paginated<ProjectTask>): Paginated<ProjectTask> {
    return {
        items: sortTasks(items),
        total: current?.total ?? items.length,
        limit: current?.limit ?? items.length,
        offset: current?.offset ?? 0,
    };
}

export function useProjectDetail() {
    const { projectId = "" } = useParams();
    const navigate = useNavigate();
    const client = useQueryClient();
    const [taskView, setTaskView] = useState<TaskView>("board");
    const [selectedTaskId, setSelectedTaskId] = useState<string | null>(null);
    const [taskDrawerOpen, setTaskDrawerOpen] = useState(false);
    const taskForm = useForm<TaskDraft>({
        resolver: zodResolver(projectTaskSchema),
        defaultValues: EMPTY_TASK_DRAFT,
        mode: "onBlur",
    });
    const [taskError, setTaskError] = useState("");
    const [draggingTaskId, setDraggingTaskId] = useState<string | null>(null);
    const projectQuery = useQuery({
        queryKey: queryKeys.projects.detail(projectId),
        queryFn: ({ signal }) => getProject(projectId, { signal }),
        enabled: Boolean(projectId),
    });
    const tasksQuery = useQuery({
        queryKey: queryKeys.projects.tasks(projectId),
        queryFn: ({ signal }) => listProjectTasks(projectId, { signal }),
        enabled: Boolean(projectId),
    });
    const usersQuery = useQuery({
        queryKey: queryKeys.users.directory,
        queryFn: ({ signal }) => listUserDirectory({ signal }),
        staleTime: QUERY_STALE_TIMES.userDirectory,
    });
    const orderedTasks = useMemo(() => sortTasks(tasksQuery.data?.items ?? []), [tasksQuery.data]);
    const selectedTask = orderedTasks.find((task) => task.id === selectedTaskId) ?? null;
    const reset = () => {
        setSelectedTaskId(null);
        taskForm.reset(EMPTY_TASK_DRAFT);
        setTaskError("");
    };
    const select = (task: ProjectTask) => {
        setSelectedTaskId(task.id);
        taskForm.reset(taskToDraft(task));
        setTaskError("");
    };
    const saveTask = (task: ProjectTask) =>
        client.setQueryData<Paginated<ProjectTask>>(queryKeys.projects.tasks(projectId), (current) =>
            tasksPage((current?.items ?? []).filter((item) => item.id !== task.id).concat(task), current),
        );
    const removeTask = (taskId: string) =>
        client.setQueryData<Paginated<ProjectTask>>(queryKeys.projects.tasks(projectId), (current) => ({
            items: (current?.items ?? []).filter((item) => item.id !== taskId),
            total: Math.max(0, (current?.total ?? 0) - 1),
            limit: current?.limit ?? 0,
            offset: current?.offset ?? 0,
        }));
    const createMutation = useMutation({
        mutationFn: (draft: TaskDraft) => createProjectTask(projectId, createPayload(draft)),
        onSuccess: (task) => {
            saveTask(task);
            reset();
            setTaskDrawerOpen(false);
            void client.invalidateQueries({ queryKey: queryKeys.projects.all });
            notify({ message: "Task created.", severity: "success" });
        },
        onError: (error) => setTaskError(getQueryErrorMessage(error, "Failed to create task.")),
    });
    const updateMutation = useMutation({
        mutationFn: (vars: { taskId: string; draft: TaskDraft }) =>
            updateProjectTask(projectId, vars.taskId, updatePayload(vars.draft)),
        onSuccess: (task) => {
            saveTask(task);
            select(task);
            notify({ message: "Task updated.", severity: "success" });
        },
        onError: (error) => setTaskError(getQueryErrorMessage(error, "Failed to update task.")),
    });
    const deleteMutation = useMutation({
        mutationFn: (vars: { taskId: string }) => deleteProjectTask(projectId, vars.taskId),
        onSuccess: (_result, vars) => {
            removeTask(vars.taskId);
            reset();
            setTaskDrawerOpen(false);
            notify({ message: "Task deleted.", severity: "success" });
        },
        onError: (error) => setTaskError(getQueryErrorMessage(error, "Failed to delete task.")),
    });
    const moveMutation = useMutation({
        mutationFn: (vars: { taskId: string; status: ProjectTaskStatus; beforeTaskId: string | null }) =>
            moveProjectTask(projectId, {
                task_id: vars.taskId,
                status: vars.status,
                before_task_id: vars.beforeTaskId,
            }),
        onSuccess: (tasks) =>
            client.setQueryData<Paginated<ProjectTask>>(queryKeys.projects.tasks(projectId), (current) =>
                tasksPage(tasks, current),
            ),
        onError: () => {
            void client.invalidateQueries({ queryKey: queryKeys.projects.tasks(projectId) });
            notify({ message: "Failed to move task.", severity: "error" });
        },
    });
    const submit = taskForm.handleSubmit((draft) => {
        if (selectedTaskId) updateMutation.mutate({ taskId: selectedTaskId, draft });
        else createMutation.mutate(draft);
    });
    const openNewTask = () => {
        createMutation.reset();
        deleteMutation.reset();
        reset();
        setTaskDrawerOpen(true);
    };
    const openTask = (task: ProjectTask) => {
        createMutation.reset();
        deleteMutation.reset();
        select(task);
        setTaskDrawerOpen(true);
    };
    const drop = (status: ProjectTaskStatus, beforeId?: string, overrideId?: string) => {
        const activeId = overrideId ?? draggingTaskId;
        if (!activeId || moveMutation.isPending) return;
        if (beforeId === activeId) {
            setDraggingTaskId(null);
            return;
        }
        const tasks = tasksQuery.data?.items ?? [];
        const active = tasks.find((task) => task.id === activeId);
        if (!active) return;
        const next = moveTaskInList(tasks, activeId, status, beforeId ?? null);
        client.setQueryData<Paginated<ProjectTask>>(queryKeys.projects.tasks(projectId), (current) =>
            tasksPage(next, current),
        );
        setDraggingTaskId(null);
        moveMutation.mutate({ taskId: activeId, status, beforeTaskId: beforeId ?? null });
    };
    return {
        projectId,
        navigate,
        projectQuery,
        tasksQuery,
        usersQuery,
        orderedTasks,
        selectedTask,
        selectedTaskId,
        taskView,
        setTaskView,
        taskForm,
        taskError,
        draggingTaskId,
        setDraggingTaskId,
        taskDrawerOpen,
        setTaskDrawerOpen,
        openNewTask,
        openTask,
        createMutation,
        updateMutation,
        deleteMutation,
        moveMutation,
        reset,
        select,
        submit,
        drop,
    };
}
export type ProjectDetailModel = ReturnType<typeof useProjectDetail>;
