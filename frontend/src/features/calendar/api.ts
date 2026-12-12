import { apiFetch, type ApiRequestOptions } from "@/lib/api";
import type { ProjectTaskPriority, ProjectTaskStatus } from "@/features/projects/api";

export type CalendarItemType = "event" | "appointment" | "task";
type CalendarItemSource = "planner" | "task";

export type CalendarItem = {
    id: string;
    source: CalendarItemSource;
    type: CalendarItemType;
    title: string;
    description: string | null;
    date: string;
    start_time: string | null;
    end_time: string | null;
    project_id: string | null;
    project_name: string | null;
    priority: ProjectTaskPriority | null;
    status: ProjectTaskStatus | null;
    created_at: string;
};

type CalendarItemsPage = { items: CalendarItem[]; total: number; limit: number; offset: number };

export async function listCalendarItemsPage(
    startDate: string,
    endDate: string,
    offset: number,
    options?: ApiRequestOptions,
): Promise<CalendarItemsPage> {
    const params = new URLSearchParams({
        start_date: startDate,
        end_date: endDate,
        limit: "200",
        offset: String(offset),
    });
    return apiFetch(`/calendar/items?${params.toString()}`, options);
}

export async function listCalendarItems(
    startDate: string,
    endDate: string,
    options?: ApiRequestOptions,
): Promise<CalendarItem[]> {
    const items: CalendarItem[] = [];
    for (;;) {
        const page = await listCalendarItemsPage(startDate, endDate, items.length, options);
        items.push(...page.items);
        if (items.length >= page.total || page.items.length === 0) return items;
    }
}

export async function createCalendarItem(payload: {
    type: CalendarItemType;
    title: string;
    description?: string | null;
    date: string;
    start_time?: string | null;
    end_time?: string | null;
    project_id?: string | null;
    priority?: ProjectTaskPriority | null;
    assignee_id?: string | null;
}): Promise<CalendarItem> {
    return apiFetch("/calendar/items", {
        method: "POST",
        body: JSON.stringify(payload),
    });
}
