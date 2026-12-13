import { render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import AdminUsersPage from "./AdminUsersPage";

vi.mock("../../app/AdministrationTabs", () => ({ AdministrationTabs: () => null }));
vi.mock("../../lib/use-mobile", () => ({ useIsMobile: () => false }));
vi.mock("../identity/useAuth", () => ({ useAuth: () => ({ currentUser: { id: "admin-1" } }) }));
vi.mock("./useAdminUsers", () => ({
    ADMIN_USERS_PAGE_SIZE: 20,
    useAdminUsers: () => ({
        search: "",
        setSearch: vi.fn(),
        page: 0,
        setPage: vi.fn(),
        users: [],
        usersQuery: {
            data: { total: 12 },
            isLoading: false,
            isError: false,
            error: null,
            refetch: vi.fn(),
        },
        statusMutation: { isPending: false, variables: undefined, mutate: vi.fn() },
        activeCount: 2,
        verifiedCount: 3,
    }),
}));

describe("AdminUsersPage", () => {
    it("shows the user counts as badges in the directory header", () => {
        render(<AdminUsersPage />);

        const card = screen.getByRole("heading", { name: "User directory" }).closest('[data-slot="card"]');
        expect(card).not.toBeNull();
        expect(within(card as HTMLElement).getByText("Total users: 12")).toBeInTheDocument();
        expect(within(card as HTMLElement).getByText("Active on page: 2")).toBeInTheDocument();
        expect(within(card as HTMLElement).getByText("Verified on page: 3")).toBeInTheDocument();
        expect(screen.queryByText("Accounts matching the current search and pagination scope")).not.toBeInTheDocument();
    });
});
