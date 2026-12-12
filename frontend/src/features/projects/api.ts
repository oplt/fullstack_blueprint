import { apiFetch, paginationParams, type ApiRequestOptions, type Paginated } from "@/lib/api";
import type {
    ProjectMemberResponse,
    ProjectResponse,
    ProjectTaskResponse,
    ProjectTaskSummaryResponse,
} from "@/lib/generated/types";

export type Project = ProjectResponse;
export type ProjectTask = ProjectTaskResponse;
export type ProjectTaskStatus = ProjectTask["status"];
export type ProjectTaskPriority = ProjectTask["priority"];
export type ProjectMember = ProjectMemberResponse;
export type ProjectTaskSummary = ProjectTaskSummaryResponse;

export async function listProjects(
    options?: ApiRequestOptions,
    page?: { limit: number; offset: number },
): Promise<Paginated<Project>> {
    return apiFetch<Paginated<Project>>(`/projects?${paginationParams(page ?? { limit: 50 })}`, options);
}

export async function getProject(projectId: string, options?: ApiRequestOptions): Promise<Project> {
    return apiFetch(`/projects/${projectId}`, options);
}

export async function createProject(payload: { name: string; description?: string }): Promise<Project> {
    return apiFetch("/projects", {
        method: "POST",
        body: JSON.stringify(payload),
    });
}

export async function listProjectTasks(
    projectId: string,
    options?: ApiRequestOptions,
    page?: { limit: number; offset: number },
): Promise<Paginated<ProjectTask>> {
    return apiFetch<Paginated<ProjectTask>>(
        `/projects/${projectId}/tasks?${paginationParams(page ?? { limit: 50 })}`,
        options,
    );
}

export function listProjectMembers(
    projectId: string,
    options?: ApiRequestOptions,
    page: { limit: number; offset: number } = { limit: 50, offset: 0 },
): Promise<Paginated<ProjectMember>> {
    return apiFetch(`/projects/${projectId}/members?${paginationParams(page)}`, options);
}

export async function getProjectTaskSummary(
    projectId: string,
    options?: ApiRequestOptions,
): Promise<ProjectTaskSummary> {
    return apiFetch(`/projects/${projectId}/task-summary`, options);
}

export async function createProjectTask(
    projectId: string,
    payload: {
        title: string;
        description?: string;
        status: ProjectTaskStatus;
        priority: ProjectTaskPriority;
        due_date?: string | null;
        assignee_id?: string | null;
    },
): Promise<ProjectTask> {
    return apiFetch(`/projects/${projectId}/tasks`, {
        method: "POST",
        body: JSON.stringify(payload),
    });
}

export async function updateProjectTask(
    projectId: string,
    taskId: string,
    payload: Partial<{
        title: string;
        description: string | null;
        status: ProjectTaskStatus;
        priority: ProjectTaskPriority;
        due_date: string | null;
        assignee_id: string | null;
    }>,
): Promise<ProjectTask> {
    return apiFetch(`/projects/${projectId}/tasks/${taskId}`, {
        method: "PATCH",
        body: JSON.stringify(payload),
    });
}

export async function deleteProjectTask(projectId: string, taskId: string): Promise<void> {
    return apiFetch(`/projects/${projectId}/tasks/${taskId}`, {
        method: "DELETE",
    });
}

export async function moveProjectTask(
    projectId: string,
    payload: {
        task_id: string;
        status: ProjectTaskStatus;
        before_task_id?: string | null;
    },
): Promise<ProjectTask> {
    return apiFetch(`/projects/${projectId}/tasks/move`, {
        method: "PUT",
        body: JSON.stringify(payload),
    });
}
