import { notify } from "../../lib/notify";
import { useMemo, useState } from "react";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate, useParams } from "react-router-dom";
import { createProjectTask, deleteProjectTask, getProject, listProjectTasks, reorderProjectTasks, updateProjectTask, type ProjectTask, type ProjectTaskStatus } from "@/features/projects/api";
import { listUserDirectory } from "@/features/identity/usersApi";
import { queryKeys } from "../../lib/queryKeys";
import { QUERY_STALE_TIMES } from "../../lib/queryTiming";
import { getQueryErrorMessage } from "../../lib/queryErrors";
import { EMPTY_TASK_DRAFT, projectTaskSchema, sortTasks, taskToDraft, TASK_STATUS_OPTIONS, type TaskDraft, type TaskView } from "./projectTaskModel";

export function useProjectDetail() {
    const { projectId = "" } = useParams(); const navigate = useNavigate(); const client = useQueryClient(); const [taskView, setTaskView] = useState<TaskView>("board"); const [selectedTaskId, setSelectedTaskId] = useState<string | null>(null);
    const [taskDrawerOpen, setTaskDrawerOpen] = useState(false);
    const taskForm = useForm<TaskDraft>({ resolver: zodResolver(projectTaskSchema), defaultValues: EMPTY_TASK_DRAFT, mode: "onBlur" });
    const [taskError, setTaskError] = useState("");
    const [draggingTaskId, setDraggingTaskId] = useState<string | null>(null);
    const projectQuery = useQuery({ queryKey: queryKeys.projects.detail(projectId), queryFn: ({ signal }) => getProject(projectId, { signal }), enabled: Boolean(projectId) });
    const tasksQuery = useQuery({ queryKey: queryKeys.projects.tasks(projectId), queryFn: ({ signal }) => listProjectTasks(projectId, { signal }), enabled: Boolean(projectId) });
    const usersQuery = useQuery({ queryKey: queryKeys.users.directory, queryFn: ({ signal }) => listUserDirectory({ signal }), staleTime: QUERY_STALE_TIMES.userDirectory });
    const orderedTasks = useMemo(() => sortTasks(tasksQuery.data ?? []), [tasksQuery.data]); const selectedTask = orderedTasks.find((task) => task.id === selectedTaskId) ?? null;
    const reset = () => { setSelectedTaskId(null); taskForm.reset(EMPTY_TASK_DRAFT); setTaskError(""); };
    const select = (task: ProjectTask) => { setSelectedTaskId(task.id); taskForm.reset(taskToDraft(task)); setTaskError(""); };
    const saveCache = (task: ProjectTask) => client.setQueryData<ProjectTask[]>(queryKeys.projects.tasks(projectId), (current) => sortTasks((current ?? []).filter((item) => item.id !== task.id).concat(task)));
    const createMutation = useMutation({ mutationFn: () => { const draft = taskForm.getValues(); return createProjectTask(projectId, { title: draft.title.trim(), description: draft.description.trim() || undefined, status: draft.status, priority: draft.priority, due_date: draft.due_date || null, assignee_id: draft.assignee_id || null }); },
        onSuccess: (task) => { saveCache(task); reset(); setTaskDrawerOpen(false); void client.invalidateQueries({ queryKey: queryKeys.projects.all }); notify({ message: "Task created.", severity: "success" }); },
        onError: (error) => setTaskError(getQueryErrorMessage(error, "Failed to create task.")) });
    const updateMutation = useMutation({ mutationFn: () => { const draft = taskForm.getValues(); return updateProjectTask(projectId, selectedTaskId ?? "", { title: draft.title.trim(), description: draft.description.trim() || null, status: draft.status, priority: draft.priority, due_date: draft.due_date || null, assignee_id: draft.assignee_id || null }); },
        onSuccess: (task) => { saveCache(task); select(task); notify({ message: "Task updated.", severity: "success" }); },
        onError: (error) => setTaskError(getQueryErrorMessage(error, "Failed to update task.")) });
    const deleteMutation = useMutation({ mutationFn: () => deleteProjectTask(projectId, selectedTaskId ?? ""), onSuccess: () => { client.setQueryData<ProjectTask[]>(queryKeys.projects.tasks(projectId), (current) => (current ?? []).filter((task) => task.id !== selectedTaskId)); reset(); setTaskDrawerOpen(false); notify({ message: "Task deleted.", severity: "success" }); }, onError: (error) => setTaskError(getQueryErrorMessage(error, "Failed to delete task.")) });
    const reorderMutation = useMutation({ mutationFn: (payload: { columns: Array<{ status: ProjectTaskStatus; task_ids: string[] }> }) => reorderProjectTasks(projectId, payload), onSuccess: (tasks) => client.setQueryData(queryKeys.projects.tasks(projectId), sortTasks(tasks)), onError: () => { void client.invalidateQueries({ queryKey: queryKeys.projects.tasks(projectId) }); notify({ message: "Failed to reorder tasks.", severity: "error" }); } });
    const submit = taskForm.handleSubmit(() => { if (selectedTaskId) updateMutation.mutate(); else createMutation.mutate(); });
    const openNewTask = () => { createMutation.reset(); deleteMutation.reset(); reset(); setTaskDrawerOpen(true); };
    const openTask = (task: ProjectTask) => { createMutation.reset(); deleteMutation.reset(); select(task); setTaskDrawerOpen(true); };
    const drop = (status: ProjectTaskStatus, beforeId?: string, overrideId?: string) => {
        const activeId = overrideId ?? draggingTaskId; const tasks = tasksQuery.data; if (!activeId || !tasks || reorderMutation.isPending) return;
        if (beforeId === activeId) { setDraggingTaskId(null); return; } const active = tasks.find((task) => task.id === activeId); if (!active) return;
        const columns = Object.fromEntries(TASK_STATUS_OPTIONS.map((option) => [option.value, [] as ProjectTask[]])) as Record<ProjectTaskStatus, ProjectTask[]>;
        tasks.forEach((task) => { if (task.id !== activeId) columns[task.status].push(task); }); const target = columns[status]; const index = beforeId ? target.findIndex((task) => task.id === beforeId) : -1;
        target.splice(index < 0 ? target.length : index, 0, { ...active, status }); const next = sortTasks(TASK_STATUS_OPTIONS.flatMap((option) => columns[option.value].map((task, position) => ({ ...task, status: option.value, position }))));
        client.setQueryData(queryKeys.projects.tasks(projectId), next); reorderMutation.mutate({ columns: TASK_STATUS_OPTIONS.map((option) => ({ status: option.value, task_ids: next.filter((task) => task.status === option.value).sort((a, b) => a.position - b.position).map((task) => task.id) })) }); setDraggingTaskId(null);
    };
    return { projectId, navigate, projectQuery, tasksQuery, usersQuery, orderedTasks, selectedTask, selectedTaskId, taskView, setTaskView,
        taskForm, taskError, draggingTaskId, setDraggingTaskId, taskDrawerOpen, setTaskDrawerOpen, openNewTask, openTask,
        createMutation, updateMutation, deleteMutation, reorderMutation, reset, select, submit, drop };
}
export type ProjectDetailModel = ReturnType<typeof useProjectDetail>;
