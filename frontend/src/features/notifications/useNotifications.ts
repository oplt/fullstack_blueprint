import { useQuery } from "@tanstack/react-query";

import { getNotificationCounts, listNotifications } from "@/features/notifications/api";
import { queryKeys } from "../../lib/queryKeys";
import { NOTIFICATIONS_REFETCH_INTERVAL_MS, QUERY_STALE_TIMES } from "../../lib/queryTiming";

export function useNotificationsPage(page: number) {
    return useQuery({
        queryKey: [...queryKeys.notifications.all, "page", page],
        queryFn: ({ signal }) => listNotifications(page, { signal }),
        refetchInterval: NOTIFICATIONS_REFETCH_INTERVAL_MS,
    });
}

export function useNotificationCounts(enabled = true) {
    return useQuery({
        queryKey: queryKeys.notifications.counts,
        queryFn: ({ signal }) => getNotificationCounts({ signal }),
        enabled,
        staleTime: QUERY_STALE_TIMES.notifications,
        refetchInterval: NOTIFICATIONS_REFETCH_INTERVAL_MS,
    });
}
