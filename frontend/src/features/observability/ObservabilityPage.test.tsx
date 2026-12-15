import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import ObservabilityPage from "./ObservabilityPage";
import { getObservabilityLinks, getObservabilityStatus } from "./api";
import type { ObservabilityLinks, ObservabilityStatus } from "./types";
import { useAuth } from "../identity/useAuth";

vi.mock("../identity/useAuth", () => ({
    useAuth: vi.fn(() => ({ isAdmin: true })),
}));

vi.mock("./api", () => ({
    getObservabilityLinks: vi.fn(),
    getObservabilityStatus: vi.fn(),
}));

const links: ObservabilityLinks = {
    grafana_base_url: { url: "http://localhost:3001", configured: true, allowed: true },
    prometheus_url: { url: "http://localhost:9090/graph", configured: true, allowed: true },
    tempo_explore_url: { url: "http://localhost:3001/explore", configured: true, allowed: true },
    dashboards: {
        application_overview: {
            url: "http://localhost:3001/d/fastapi-overview/fastapi-overview",
            configured: true,
            allowed: true,
        },
        api: { url: "http://localhost:3001/d/api/backend-api", configured: true, allowed: true },
        frontend: { url: null, configured: false, allowed: true },
        database: { url: null, configured: false, allowed: true },
        cache: { url: null, configured: false, allowed: true },
        workers: { url: null, configured: false, allowed: true },
        scheduled_tasks: { url: null, configured: false, allowed: true },
        errors: { url: "http://localhost:3001/d/errors/errors", configured: true, allowed: true },
    },
};

const status: ObservabilityStatus = {
    api: { status: "healthy", detail: "API is responding", last_checked_at: "2026-06-13T12:00:00Z" },
    frontend: { status: "unknown", detail: "Frontend status check is not configured" },
    database: { status: "healthy", detail: "Database connection OK" },
    cache: { status: "unknown", detail: "Cache check is unavailable" },
    workers: { status: "unknown", detail: "Worker queue depth check is not configured", queue_depth: null },
    background_jobs: { status: "unknown", detail: "Background job health check is not configured" },
    error_rate: { status: "unknown", detail: "Error-rate summary is available in Grafana" },
    request_latency: { status: "unknown", detail: "Request latency summary is available in Grafana" },
    prometheus: { status: "healthy", detail: "Prometheus is reachable", url: "http://localhost:9090" },
    grafana: { status: "healthy", detail: "Grafana is reachable", url: "http://localhost:3001" },
    tempo: { status: "unknown", detail: "Tempo is not reachable", url: "http://localhost:3200" },
};

function renderPage() {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false } },
    });

    return render(
        <QueryClientProvider client={queryClient}>
            <MemoryRouter initialEntries={["/admin/observability"]}>
                <ObservabilityPage />
            </MemoryRouter>
        </QueryClientProvider>,
    );
}

describe("ObservabilityPage", () => {
    beforeEach(() => {
        vi.mocked(useAuth).mockReturnValue({ isAdmin: true } as ReturnType<typeof useAuth>);
        vi.mocked(getObservabilityLinks).mockResolvedValue(links);
        vi.mocked(getObservabilityStatus).mockResolvedValue(status);
    });

    afterEach(() => {
        vi.restoreAllMocks();
    });

    it("renders the observability tabs with context selected by default", () => {
        vi.mocked(getObservabilityLinks).mockReturnValue(new Promise(() => undefined));
        vi.mocked(getObservabilityStatus).mockReturnValue(new Promise(() => undefined));

        renderPage();

        expect(screen.getByRole("tab", { name: "Investigation context" })).toHaveAttribute("aria-selected", "true");
        expect(screen.getByRole("tab", { name: "System health" })).toBeInTheDocument();
        expect(screen.queryByRole("tab", { name: "Shortcuts" })).not.toBeInTheDocument();
        expect(screen.getByLabelText("Service")).toBeInTheDocument();
    });

    it("renders a loading state", async () => {
        vi.mocked(getObservabilityLinks).mockReturnValue(new Promise(() => undefined));
        vi.mocked(getObservabilityStatus).mockReturnValue(new Promise(() => undefined));

        renderPage();
        await userEvent.click(screen.getByRole("tab", { name: "System health" }));

        expect(screen.queryByText("API Status")).not.toBeInTheDocument();
    });

    it("moves matching shortcut actions onto health cards", async () => {
        renderPage();

        await userEvent.click(screen.getByRole("tab", { name: "System health" }));
        expect(await screen.findByText("API Status")).toBeInTheDocument();
        expect(screen.getByRole("button", { name: /open api view/i })).toBeInTheDocument();
        expect(screen.getByText("Scheduled Tasks")).toBeInTheDocument();
    });

    it("uses the overview dashboard when a specialized health dashboard is missing", async () => {
        renderPage();
        await userEvent.click(screen.getByRole("tab", { name: "System health" }));

        expect(await screen.findByText("Frontend Status")).toBeInTheDocument();
        expect(screen.getByRole("button", { name: /open frontend view/i })).toBeEnabled();
        expect(screen.getAllByRole("button", { name: /open workers/i })).toHaveLength(2);
        expect(screen.getAllByRole("button", { name: /open workers/i })[0]).toBeEnabled();
        expect(screen.getByRole("button", { name: /open latency view/i })).toBeEnabled();
        expect(screen.getByRole("button", { name: /open schedules/i })).toBeEnabled();
    });

    it("opens Grafana links in a new tab", async () => {
        const open = vi.spyOn(window, "open").mockImplementation(() => null);
        renderPage();
        await userEvent.click(screen.getByRole("tab", { name: "System health" }));

        const apiButton = await screen.findByRole("button", { name: /open api view/i });
        expect(apiButton).toBeEnabled();
        await userEvent.click(apiButton);

        expect(open).toHaveBeenCalledWith(
            expect.stringContaining("http://localhost:3001/d/api/backend-api"),
            "_blank",
            "noopener,noreferrer",
        );
    });

    it("disables the Grafana button when Grafana is unreachable", async () => {
        vi.mocked(getObservabilityStatus).mockResolvedValue({
            ...status,
            grafana: { status: "down", detail: "Grafana is not reachable", url: "http://localhost:3001" },
        });

        renderPage();

        await waitFor(() => expect(screen.getByRole("button", { name: /open grafana/i })).toBeDisabled());
    });
});
