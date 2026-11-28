import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import { listProjects, createProject } from "@/features/projects/api";
import ProjectsPage from "./ProjectsPage";

function page<T>(items: T[]) {
    return { items, total: items.length, limit: 50, offset: 0 };
}

vi.mock("@/features/projects/api", () => ({ listProjects: vi.fn(), createProject: vi.fn() }));
vi.mock("../platform/hooks", () => ({
    usePlatformMetadata: () => ({ data: { core_domain_singular: "Project", core_domain_plural: "Projects" } }),
}));

function renderPage() {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
        <QueryClientProvider client={client}>
            <MemoryRouter initialEntries={["/projects"]}>
                <ProjectsPage />
            </MemoryRouter>
        </QueryClientProvider>,
    );
    return client;
}

describe("ProjectsPage create drawer", () => {
    it("opens the editor as a dialog and keeps it closed by default", async () => {
        vi.mocked(listProjects).mockResolvedValue(page([]));
        const user = userEvent.setup();
        renderPage();

        expect(screen.queryByRole("dialog")).toBeNull();

        await user.click(screen.getByRole("button", { name: /new project/i }));
        const dialog = await screen.findByRole("dialog", { name: "Create Project" });
        expect(dialog).toBeInTheDocument();

        await user.click(screen.getByRole("button", { name: "Close" }));
        await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    });

    it("submits the form and closes after a successful create", async () => {
        vi.mocked(listProjects).mockResolvedValue(page([]));
        vi.mocked(createProject).mockResolvedValue({
            id: "p1",
            name: "Acme",
            description: null,
            created_at: "2024-01-01T00:00:00Z",
        });
        const user = userEvent.setup();
        renderPage();

        await user.click(screen.getByRole("button", { name: /new project/i }));
        const dialog = await screen.findByRole("dialog", { name: "Create Project" });
        await user.type(screen.getByLabelText("Project name"), "Acme");
        await user.click(screen.getByRole("button", { name: "Create Project" }));

        await waitFor(() => expect(createProject).toHaveBeenCalledWith(expect.objectContaining({ name: "Acme" })));
        await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
        expect(dialog).not.toBeInTheDocument();
    });
});
