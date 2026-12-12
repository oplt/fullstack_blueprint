import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderHook, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { getNotificationCounts, listNotifications } from "@/features/notifications/api";
import { queryKeys } from "../../lib/queryKeys";
import { useNotificationCounts, useNotificationsPage } from "./useNotifications";

vi.mock("./api", () => ({ getNotificationCounts: vi.fn(), listNotifications: vi.fn() }));

function createWrapper() {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    function Wrapper({ children }: { children: React.ReactNode }) {
        return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
    }
    return { client, Wrapper };
}

describe("notification queries", () => {
    it("loads a later page with its own cache key", async () => {
        vi.mocked(listNotifications).mockResolvedValue({ items: [], total: 51, limit: 50, offset: 50 });
        const { client, Wrapper } = createWrapper();
        const { result } = renderHook(() => useNotificationsPage(1), { wrapper: Wrapper });

        await waitFor(() => expect(result.current.isSuccess).toBe(true));
        expect(listNotifications).toHaveBeenCalledWith(1, expect.objectContaining({ signal: expect.anything() }));
        expect(client.getQueryData([...queryKeys.notifications.all, "page", 1])).toMatchObject({ total: 51 });
    });

    it("uses server counts rather than the visible page length", async () => {
        vi.mocked(getNotificationCounts).mockResolvedValue({ total: 51, unread: 3 });
        const { client, Wrapper } = createWrapper();
        const { result } = renderHook(() => useNotificationCounts(), { wrapper: Wrapper });

        await waitFor(() => expect(result.current.data?.unread).toBe(3));
        expect(client.getQueryData(queryKeys.notifications.counts)).toEqual({ total: 51, unread: 3 });
    });
});
