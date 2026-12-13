import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { AdminUsersDirectory } from "./AdminUsersDirectory";

const users = [
    {
        id: "admin-1",
        email: "admin@example.test",
        full_name: "Admin",
        is_verified: true,
        is_active: true,
        created_at: "2026-01-01T00:00:00Z",
        roles: ["user", "admin"],
    },
    {
        id: "user-2",
        email: "user@example.test",
        full_name: "User",
        is_verified: true,
        is_active: true,
        created_at: "2026-01-01T00:00:00Z",
        roles: ["user"],
    },
];

describe("AdminUsersDirectory", () => {
    it("prevents self deactivation and overlapping status changes", () => {
        const props = {
            users,
            isMobile: false,
            isUpdating: false,
            currentUserId: "admin-1",
            onStatusChange: vi.fn(),
        };
        const view = render(<AdminUsersDirectory {...props} />);

        expect(screen.getByRole("switch", { name: "Deactivate Admin" })).toHaveAttribute("aria-disabled", "true");
        expect(screen.getByRole("switch", { name: "Deactivate User" })).not.toHaveAttribute("aria-disabled");

        view.rerender(<AdminUsersDirectory {...props} isUpdating />);
        expect(screen.getByRole("switch", { name: "Deactivate User" })).toHaveAttribute("aria-disabled", "true");
    });
});
