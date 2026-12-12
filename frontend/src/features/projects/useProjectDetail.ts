import { notify } from "../../lib/notify";
import { useMemo, useState } from "react";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate, useParams } from "react-router-dom";
import {
    createProjectTask,
    deleteProjectTask,
    getProject,
    listProjectMembers,
    listProjectTasks,
    getProjectTaskSummary,
    moveProjectTask,
    updateProjectTask,
    type ProjectTask,
    type ProjectTaskStatus,
} from "@/features/projects/api";
import type { Paginated } from "@/lib/api";
import { queryKeys } from "../../lib/queryKeys";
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

export function useProjectDetail() {
    const { projectId = "" } = useParams();
    const navigate = useNavigate();
    const client = useQueryClient();
    const [taskView, setTaskView] = useState<TaskView>("board");
    const [taskPage, setTaskPage] = useState(0);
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
        queryKey: [...queryKeys.projects.tasks(projectId), "page", taskPage],
        queryFn: ({ signal }) => listProjectTasks(projectId, { signal }, { limit: 50, offset: taskPage * 50 }),
        enabled: Boolean(projectId),
    });
    const summaryQuery = useQuery({
        queryKey: queryKeys.projects.summary(projectId),
        queryFn: ({ signal }) => getProjectTaskSummary(projectId, { signal }),
        enabled: Boolean(projectId),
    });
    const usersQuery = useInfiniteQuery({
        queryKey: queryKeys.projects.members(projectId),
        queryFn: ({ signal, pageParam }) => listProjectMembers(projectId, { signal }, { limit: 50, offset: pageParam }),
        enabled: Boolean(projectId) && taskDrawerOpen,
        initialPageParam: 0,
        getNextPageParam: (lastPage) =>
            lastPage.offset + lastPage.limit < lastPage.total ? lastPage.offset + lastPage.limit : undefined,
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
    const invalidateTaskData = async () => {
        await Promise.all([
            client.invalidateQueries({ queryKey: queryKeys.projects.tasks(projectId) }),
            client.invalidateQueries({ queryKey: queryKeys.projects.summary(projectId) }),
        ]);
    };
    const createMutation = useMutation({
        mutationFn: (draft: TaskDraft) => createProjectTask(projectId, createPayload(draft)),
        onSuccess: async () => {
            reset();
            setTaskDrawerOpen(false);
            await invalidateTaskData();
            notify({ message: "Task created.", severity: "success" });
        },
        onError: (error) => setTaskError(getQueryErrorMessage(error, "Failed to create task.")),
    });
    const updateMutation = useMutation({
        mutationFn: (vars: { taskId: string; draft: TaskDraft }) =>
            updateProjectTask(projectId, vars.taskId, updatePayload(vars.draft)),
        onSuccess: async (task) => {
            select(task);
            await invalidateTaskData();
            notify({ message: "Task updated.", severity: "success" });
        },
        onError: (error) => setTaskError(getQueryErrorMessage(error, "Failed to update task.")),
    });
    const deleteMutation = useMutation({
        mutationFn: (vars: { taskId: string }) => deleteProjectTask(projectId, vars.taskId),
        onSuccess: async () => {
            reset();
            setTaskDrawerOpen(false);
            await invalidateTaskData();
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
        onMutate: async (vars) => {
            const taskKey = [...queryKeys.projects.tasks(projectId), "page", taskPage];
            await client.cancelQueries({ queryKey: taskKey });
            const previous = client.getQueryData<Paginated<ProjectTask>>(taskKey);
            if (previous) {
                client.setQueryData(taskKey, {
                    ...previous,
                    items: moveTaskInList(previous.items, vars.taskId, vars.status, vars.beforeTaskId),
                });
            }
            return { previous, taskKey };
        },
        onError: (_error, _vars, context) => {
            if (context?.previous) {
                client.setQueryData(context.taskKey, context.previous);
            }
            notify({ message: "Failed to move task.", severity: "error" });
        },
        onSettled: () => invalidateTaskData(),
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
        setDraggingTaskId(null);
        moveMutation.mutate({ taskId: activeId, status, beforeTaskId: beforeId ?? null });
    };
    return {
        projectId,
        navigate,
        projectQuery,
        tasksQuery,
        summaryQuery,
        usersQuery,
        orderedTasks,
        selectedTask,
        selectedTaskId,
        taskView,
        taskPage,
        setTaskPage,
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
