import { apiFetch, paginationParams, type ApiRequestOptions, type Paginated } from "@/lib/api";

export type Notification = {
    id: string;
    type: string;
    title: string;
    body: string | null;
    is_read: boolean;
    created_at: string;
};

export type NotificationPreferences = {
    email_enabled: boolean;
    push_enabled: boolean;
    marketing_enabled: boolean;
};

export function listNotifications(page: number, options?: ApiRequestOptions): Promise<Paginated<Notification>> {
    return apiFetch(`/notifications?${paginationParams({ limit: 50, offset: page * 50 })}`, options);
}

export function getNotificationCounts(options?: ApiRequestOptions): Promise<{ total: number; unread: number }> {
    return apiFetch("/notifications/counts", options);
}

export async function markRead(id: string): Promise<void> {
    return apiFetch(`/notifications/${id}/read`, { method: "PATCH" });
}

export async function markAllRead(): Promise<void> {
    return apiFetch("/notifications/read-all", { method: "PATCH" });
}

export async function getPreferences(options?: ApiRequestOptions): Promise<NotificationPreferences> {
    return apiFetch("/notifications/preferences", options);
}

export async function updatePreferences(payload: Partial<NotificationPreferences>): Promise<NotificationPreferences> {
    return apiFetch("/notifications/preferences", {
        method: "PUT",
        body: JSON.stringify(payload),
    });
}
