import { useMutation, useQueryClient } from "@tanstack/react-query";
import {
    markAllRead,
    markRead,
    updatePreferences,
    type Notification,
    type NotificationPreferences,
} from "@/features/notifications/api";
import type { Paginated } from "@/lib/api";
import { queryKeys } from "../../lib/queryKeys";
import { useMutationErrorToast } from "../../lib/useMutationErrorToast";

export function useNotificationMutations() {
    const queryClient = useQueryClient();
    const toastMutationError = useMutationErrorToast();
    const pageFilter = {
        predicate: (query: { queryKey: readonly unknown[] }) =>
            query.queryKey[0] === "notifications" && query.queryKey[1] === "page",
    };
    const markOne = useMutation({
        mutationFn: markRead,
        onMutate: async (id) => {
            await queryClient.cancelQueries({ queryKey: queryKeys.notifications.all });
            const previous = queryClient.getQueriesData<Paginated<Notification>>(pageFilter);
            const counts = queryClient.getQueryData<{ total: number; unread: number }>(queryKeys.notifications.counts);
            const wasUnread = previous.some(([, page]) => page?.items.some((item) => item.id === id && !item.is_read));
            queryClient.setQueriesData<Paginated<Notification>>(
                pageFilter,
                (old) =>
                    old && {
                        ...old,
                        items: old.items.map((item) => (item.id === id ? { ...item, is_read: true } : item)),
                    },
            );
            if (counts && wasUnread) {
                queryClient.setQueryData(queryKeys.notifications.counts, {
                    ...counts,
                    unread: Math.max(0, counts.unread - 1),
                });
            }
            return { previous, counts };
        },
        onError: (error, _id, context) => {
            context?.previous.forEach(([key, page]) => queryClient.setQueryData(key, page));
            if (context?.counts) queryClient.setQueryData(queryKeys.notifications.counts, context.counts);
            toastMutationError(error, "Failed to mark notification as read.");
        },
        onSettled: () => void queryClient.invalidateQueries({ queryKey: queryKeys.notifications.all }),
    });
    const markAll = useMutation({
        mutationFn: markAllRead,
        onMutate: async () => {
            await queryClient.cancelQueries({ queryKey: queryKeys.notifications.all });
            const previous = queryClient.getQueriesData<Paginated<Notification>>(pageFilter);
            const counts = queryClient.getQueryData<{ total: number; unread: number }>(queryKeys.notifications.counts);
            queryClient.setQueriesData<Paginated<Notification>>(
                pageFilter,
                (old) => old && { ...old, items: old.items.map((item) => ({ ...item, is_read: true })) },
            );
            if (counts) queryClient.setQueryData(queryKeys.notifications.counts, { ...counts, unread: 0 });
            return { previous, counts };
        },
        onError: (error, _variables, context) => {
            context?.previous.forEach(([key, page]) => queryClient.setQueryData(key, page));
            if (context?.counts) queryClient.setQueryData(queryKeys.notifications.counts, context.counts);
            toastMutationError(error, "Failed to mark all notifications as read.");
        },
        onSettled: () => void queryClient.invalidateQueries({ queryKey: queryKeys.notifications.all }),
    });
    const preferences = useMutation({
        mutationFn: updatePreferences,
        onMutate: async (partial) => {
            await queryClient.cancelQueries({ queryKey: queryKeys.notifications.preferences });
            const previous = queryClient.getQueryData<NotificationPreferences>(queryKeys.notifications.preferences);
            queryClient.setQueryData<NotificationPreferences>(queryKeys.notifications.preferences, (old) => ({
                email_enabled: old?.email_enabled ?? true,
                push_enabled: old?.push_enabled ?? true,
                marketing_enabled: old?.marketing_enabled ?? false,
                ...partial,
            }));
            return { previous };
        },
        onError: (error, _partial, context) => {
            if (context?.previous) queryClient.setQueryData(queryKeys.notifications.preferences, context.previous);
            toastMutationError(error, "Failed to update notification preferences.");
        },
        onSettled: () => void queryClient.invalidateQueries({ queryKey: queryKeys.notifications.preferences }),
    });
    return { markOne, markAll, preferences };
}
