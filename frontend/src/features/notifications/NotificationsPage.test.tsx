import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { NotificationsContent } from "./NotificationsPage";

vi.mock("./useNotifications", () => ({
    useNotificationsPage: (page: number) => ({
        data: {
            items: [
                {
                    id: "n1",
                    type: "system",
                    title: page === 0 ? "Welcome" : "Older notification",
                    body: "First notification",
                    is_read: false,
                    created_at: "2026-01-01T00:00:00Z",
                },
            ],
            total: 51,
            limit: 50,
            offset: page * 50,
        },
        isLoading: false,
        isError: false,
        error: null,
        refetch: vi.fn(),
    }),
    useNotificationCounts: () => ({ data: { total: 1, unread: 1 }, isLoading: false }),
}));

vi.mock("./useNotificationPreferences", () => ({
    useNotificationPreferences: () => ({
        data: { email_enabled: true, push_enabled: false, marketing_enabled: true },
        isLoading: false,
        isError: false,
        error: null,
        refetch: vi.fn(),
    }),
}));

vi.mock("./useNotificationMutations", () => ({
    useNotificationMutations: () => ({
        markOne: { isPending: false, mutate: vi.fn(), variables: null },
        markAll: { isPending: false, mutate: vi.fn() },
        preferences: { isPending: false, mutate: vi.fn() },
    }),
}));

describe("NotificationsContent", () => {
    it("keeps the three summary metrics in a single row from compact widths", () => {
        render(<NotificationsContent />);

        const grid = screen.getByText("Unread").closest("[data-columns]");
        expect(grid).toHaveClass("@min-[640px]/page-content:grid-cols-3");
        expect(screen.getByText("All notifications")).toBeInTheDocument();
        expect(screen.getByText("Channels enabled")).toBeInTheDocument();
        expect(screen.getByText("2/3")).toBeInTheDocument();
    });

    it("opens notification pages beyond the first fifty", async () => {
        const user = userEvent.setup();
        render(<NotificationsContent />);

        expect(screen.getByText("Welcome")).toBeInTheDocument();
        await user.click(screen.getByRole("button", { name: "Next" }));
        expect(screen.getByText("Older notification")).toBeInTheDocument();
    });
});
