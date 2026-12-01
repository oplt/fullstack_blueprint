import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { NotificationsContent } from "./NotificationsPage";

vi.mock("./useNotifications", () => ({
    useNotifications: () => ({
        data: [
            {
                id: "n1",
                type: "system",
                title: "Welcome",
                body: "First notification",
                is_read: false,
                created_at: "2026-01-01T00:00:00Z",
            },
        ],
        isLoading: false,
        isError: false,
        error: null,
        refetch: vi.fn(),
    }),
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
});
