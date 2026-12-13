import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { queryKeys } from "../../lib/queryKeys";
import { getNotificationCounts } from "@/features/notifications/api";
import { listProjects } from "@/features/projects/api";
import DashboardPage from "./DashboardPage";

vi.mock("@/features/projects/api", () => ({ listProjects: vi.fn() }));
vi.mock("@/features/notifications/api", () => ({ getNotificationCounts: vi.fn() }));

describe("dashboard data", () => {
    afterEach(() => vi.clearAllMocks());

    it("loads project and notification summaries", async () => {
        vi.mocked(getNotificationCounts).mockResolvedValue({ total: 0, unread: 0 });
        vi.mocked(listProjects).mockResolvedValue({ items: [], total: 0, limit: 50, offset: 0 });
        const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
        render(
            <QueryClientProvider client={client}>
                <MemoryRouter>
                    <DashboardPage />
                </MemoryRouter>
            </QueryClientProvider>,
        );

        expect(screen.getByRole("heading", { name: "Dashboard" })).toBeInTheDocument();
        expect(screen.queryByText("Recent activity")).not.toBeInTheDocument();
        expect(screen.getByText("Projects snapshot")).toBeInTheDocument();
        expect(listProjects).toHaveBeenCalledOnce();
        expect(getNotificationCounts).toHaveBeenCalledOnce();
        await waitFor(() =>
            expect(client.getQueryCache().find({ queryKey: queryKeys.projects.all })?.state.fetchStatus).toBe("idle"),
        );
        expect(client.getQueryCache().find({ queryKey: queryKeys.notifications.counts })?.state.fetchStatus).toBe(
            "idle",
        );
        client.clear();
    });
});
