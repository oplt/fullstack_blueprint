import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
    getAgentRun,
    listAgentRuns,
    type AgentRun,
} from "@/features/agents/api";
import { getAiOverview } from "@/features/ai/overviewApi";
import { listProjects } from "@/features/projects/api";
import { listRagDocuments } from "@/features/rag/api";
import AgentView from "./AgentView";

vi.mock("../../lib/notify", () => ({ notify: vi.fn() }));
vi.mock("@/features/agents/api", () => ({
    createAgentRun: vi.fn(),
    getAgentRun: vi.fn(),
    listAgentRuns: vi.fn(),
    formatAgentCostMicros: () => "$0.00",
}));
vi.mock("@/features/ai/overviewApi", () => ({ getAiOverview: vi.fn() }));
vi.mock("@/features/projects/api", () => ({ listProjects: vi.fn() }));
vi.mock("@/features/rag/api", () => ({ listRagDocuments: vi.fn() }));
vi.mock("../../app/SettingsTabs", () => ({ SettingsTabs: () => null }));

const run: AgentRun = {
    id: "run-12345678",
    prompt_template_id: null,
    prompt_version_id: null,
    agent_id: "default",
    agent_run_id: "memory-123",
    provider_key: "local",
    model_name: "local-heuristic",
    status: "completed",
    response_format: "text",
    variables: {},
    retrieval_query: "find evidence",
    retrieved_chunk_ids: ["chunk-aaa", "chunk-bbb"],
    retrieval_degraded: false,
    memory_degraded: false,
    degradation_reason: null,
    injection_chunks_filtered: 0,
    input_messages: [{ role: "user", content: "Summarize findings" }],
    output_text: "Persisted response",
    output_json: null,
    latency_ms: 12,
    input_tokens: 3,
    output_tokens: 5,
    total_tokens: 8,
    estimated_cost_micros: 0,
    error_message: null,
    review_status: "not_requested",
    created_at: "2026-09-10T00:00:00Z",
    completed_at: "2026-09-10T00:00:01Z",
    memory_run_id: "memory-123",
};

function renderView(initialEntry = "/agent?tab=run") {
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    return render(
        <MemoryRouter initialEntries={[initialEntry]}>
            <QueryClientProvider client={queryClient}>
                <AgentView />
            </QueryClientProvider>
        </MemoryRouter>
    );
}

describe("AgentView persisted history", () => {
    beforeEach(() => {
        vi.mocked(getAiOverview).mockResolvedValue({
            providers: [],
            prompt_templates: [],
            recent_runs: [],
            documents: [],
            datasets: [],
        });
        vi.mocked(listProjects).mockResolvedValue({ items: [], total: 0, limit: 50, offset: 0 });
        vi.mocked(listRagDocuments).mockResolvedValue({ items: [], total: 0, limit: 50, offset: 0 });
        vi.mocked(listAgentRuns).mockResolvedValue({ items: [], total: 0, limit: 20, offset: 0 });
        vi.mocked(getAgentRun).mockResolvedValue(run);
    });

    afterEach(() => vi.restoreAllMocks());

    it("renders a loading placeholder before persisted history resolves", () => {
        vi.mocked(listAgentRuns).mockReturnValue(new Promise(() => undefined));

        const { container } = renderView();

        expect(container.querySelector('[role="status"][aria-busy="true"] [data-slot="skeleton"]')).toBeInTheDocument();
    });

    it("renders an empty persisted-history state", async () => {
        renderView();

        expect(await screen.findByText("No agent runs yet")).toBeInTheDocument();
    });

    it("renders a recoverable history error", async () => {
        vi.mocked(listAgentRuns).mockRejectedValue(new Error("History unavailable"));
        renderView();

        expect(await screen.findByText("History unavailable")).toBeInTheDocument();
        expect(screen.getByRole("button", { name: "Retry" })).toBeInTheDocument();
    });

    it("loads a selected persisted run and refreshes history", async () => {
        vi.mocked(listAgentRuns).mockResolvedValue({ items: [run], total: 1, limit: 20, offset: 0 });
        renderView();

        fireEvent.click(await screen.findByRole("button", { name: /run-1234.*completed/i }));

        expect(await screen.findByText("Persisted response")).toBeInTheDocument();
        fireEvent.click(screen.getByRole("tab", { name: "Run" }));
        fireEvent.click(await screen.findByRole("button", { name: "Refresh history" }));
        await waitFor(() => expect(listAgentRuns).toHaveBeenCalledTimes(2));
    });

    it("shows structured trace steps for a selected run", async () => {
        vi.mocked(listAgentRuns).mockResolvedValue({ items: [run], total: 1, limit: 20, offset: 0 });
        renderView("/agent?tab=run");

        fireEvent.click(await screen.findByRole("button", { name: /run-1234.*completed/i }));
        fireEvent.click(await screen.findByRole("tab", { name: "Trace" }));

        expect(await screen.findByText("Tool: RAG retrieve")).toBeInTheDocument();
        expect(screen.getByText("Tool: Generate")).toBeInTheDocument();
        expect(screen.getByText(/Structured steps/i)).toBeInTheDocument();
    });
});
