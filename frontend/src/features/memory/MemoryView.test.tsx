import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as api from "./api";
import { notify } from "@/lib/notify";
import MemoryView from "./MemoryView";

vi.mock("../projects/hooks", () => ({ useProjectsQuery: () => ({ enabled: false, query: {} }) }));
const auth = vi.hoisted(() => ({ actorId: "u" }));
vi.mock("../identity/useAuth", () => ({ useAuth: () => ({ currentUser: { id: auth.actorId } }) }));
vi.mock("@/lib/notify", () => ({ notify: vi.fn() }));
vi.mock("./api", async (importOriginal) => ({
    ...(await importOriginal<typeof import("./api")>()),
    listMemories: vi.fn().mockResolvedValue({ items: [], total: 0, limit: 20, offset: 0 }),
    searchMemories: vi.fn().mockResolvedValue({ items: [], status: "partial" }),
    getMemory: vi.fn(),
    listMemoryAuditLogs: vi.fn(),
    listMemoryHistory: vi.fn(),
    listMemoryVersions: vi.fn().mockResolvedValue([]),
    deleteMemory: vi.fn(),
    forgetMemory: vi.fn(),
    reviewMemory: vi.fn(),
    correctMemory: vi.fn(),
    downloadMemoryExport: vi.fn(),
}));

const pending: api.MemoryItem = {
    id: "registry:r1",
    registry_id: "r1",
    content: "The user likes concise examples.",
    status: "pending_confirmation",
    content_available: true,
    metadata: {
        user_id: "u",
        agent_id: "default",
        memory_level: "user",
        memory_type: "fact",
        source: "chat",
        version: 1,
    },
};
let client: QueryClient;
function renderWorkspace() {
    client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const view = render(
        <QueryClientProvider client={client}>
            <MemoryView />
        </QueryClientProvider>,
    );
    return {
        client,
        rerender: () =>
            view.rerender(
                <QueryClientProvider client={client}>
                    <MemoryView />
                </QueryClientProvider>,
            ),
    };
}
beforeEach(() => {
    auth.actorId = "u";
    vi.clearAllMocks();
    vi.mocked(api.listMemories).mockResolvedValue({ items: [], total: 0, limit: 20, offset: 0 });
    vi.mocked(api.listMemoryHistory).mockResolvedValue({ items: [], total: 0, limit: 10, offset: 0 });
    vi.mocked(api.searchMemories).mockResolvedValue({ items: [], status: "partial" });
});
afterEach(() => {
    cleanup();
    client?.clear();
});

describe("memory search feedback", () => {
    it("clears selected content and aborts search when the authenticated actor changes", async () => {
        vi.mocked(api.listMemories).mockResolvedValue({ items: [pending], total: 1, limit: 20, offset: 0 });
        vi.mocked(api.getMemory).mockResolvedValue(pending);
        vi.mocked(api.searchMemories).mockImplementation(() => new Promise(() => {}));
        const { rerender } = renderWorkspace();
        fireEvent.click(await screen.findByRole("button", { name: /The user likes concise examples/ }));
        expect(await screen.findByRole("button", { name: "Confirm memory" })).toBeInTheDocument();
        fireEvent.change(screen.getByLabelText("Search query"), { target: { value: "examples" } });
        fireEvent.click(screen.getByRole("button", { name: "Search memories" }));
        await waitFor(() => expect(api.searchMemories).toHaveBeenCalled());
        const signal = vi.mocked(api.searchMemories).mock.calls.at(-1)![1]!.signal;

        auth.actorId = "other";
        vi.mocked(api.listMemories).mockResolvedValue({ items: [], total: 0, limit: 20, offset: 0 });
        rerender();
        expect(screen.getByLabelText("Search query")).toHaveValue("");

        await waitFor(() =>
            expect(api.listMemories).toHaveBeenLastCalledWith(expect.objectContaining({ actorId: "other" })),
        );
        expect(signal?.aborted).toBe(true);
        expect(screen.queryByText(pending.content)).not.toBeInTheDocument();
        expect(screen.queryByRole("button", { name: "Confirm memory" })).not.toBeInTheDocument();
    });

    it("warns that empty partial results are incomplete", async () => {
        renderWorkspace();
        fireEvent.change(screen.getByLabelText("Search query"), { target: { value: "ID-9472" } });
        fireEvent.click(screen.getByRole("button", { name: "Search memories" }));
        expect(await screen.findByRole("alert")).toHaveTextContent("results may be incomplete");
        expect(screen.getByText("No matching memories")).toBeInTheDocument();
    });

    it("requires a session run and cancels submitted search on a scope switch", async () => {
        vi.mocked(api.searchMemories).mockImplementation(() => new Promise(() => {}));
        renderWorkspace();
        fireEvent.change(screen.getByLabelText("Memory level"), { target: { value: "session" } });
        fireEvent.change(screen.getByLabelText("Search query"), { target: { value: "examples" } });
        expect(screen.getByRole("button", { name: "Search memories" })).toBeDisabled();
        fireEvent.change(screen.getByLabelText("Run ID"), { target: { value: "  " } });
        fireEvent.keyDown(screen.getByLabelText("Search query"), { key: "Enter" });
        expect(api.searchMemories).not.toHaveBeenCalled();
        fireEvent.change(screen.getByLabelText("Run ID"), { target: { value: "run-1" } });
        fireEvent.click(screen.getByRole("button", { name: "Search memories" }));
        await waitFor(() =>
            expect(api.searchMemories).toHaveBeenCalledWith(
                expect.objectContaining({ run_id: "run-1", memory_levels: ["session"] }),
                expect.anything(),
            ),
        );
        const signal = vi.mocked(api.searchMemories).mock.calls.at(-1)![1]!.signal;
        fireEvent.change(screen.getByLabelText("Run ID"), { target: { value: "run-2" } });
        expect(screen.getByText("Memory list")).toBeInTheDocument();
        expect(signal?.aborted).toBe(true);
        expect(api.listMemories).toHaveBeenLastCalledWith(expect.objectContaining({ runId: "run-2", actorId: "u" }));
    });

    it.each(["confirm", "reject"] as const)(
        "reviews pending proposals with %s and invalidates management queries",
        async (action) => {
            vi.mocked(api.listMemories).mockResolvedValue({ items: [pending], total: 1, limit: 20, offset: 0 });
            vi.mocked(api.getMemory).mockResolvedValue(pending);
            vi.mocked(api.reviewMemory).mockResolvedValue({
                ...pending,
                status: action === "confirm" ? "active" : "rejected",
            });
            const { client } = renderWorkspace();
            const invalidate = vi.spyOn(client, "invalidateQueries");
            fireEvent.click(await screen.findByRole("button", { name: /The user likes concise examples/ }));
            fireEvent.click(
                await screen.findByRole("button", {
                    name: action === "confirm" ? "Confirm memory" : "Reject proposal",
                }),
            );
            await waitFor(() => expect(api.reviewMemory).toHaveBeenCalledWith(pending, action));
            await waitFor(() =>
                expect(invalidate).toHaveBeenCalledWith(
                    expect.objectContaining({
                        queryKey: ["memory"],
                        predicate: expect.any(Function),
                    }),
                ),
            );
        },
    );

    it("does not report success when review fails", async () => {
        vi.mocked(api.listMemories).mockResolvedValue({ items: [pending], total: 1, limit: 20, offset: 0 });
        vi.mocked(api.getMemory).mockResolvedValue(pending);
        vi.mocked(api.reviewMemory).mockRejectedValue(new Error("Review changed"));
        renderWorkspace();
        fireEvent.click(await screen.findByRole("button", { name: /The user likes concise examples/ }));
        fireEvent.click(await screen.findByRole("button", { name: "Confirm memory" }));
        await waitFor(() => expect(notify).toHaveBeenCalledWith(expect.objectContaining({ severity: "error" })));
        expect(notify).not.toHaveBeenCalledWith(expect.objectContaining({ severity: "success" }));
    });

    it("surfaces conflicting targets and navigates to inspect/correct them", async () => {
        const conflictingPending: api.MemoryItem = {
            ...pending,
            metadata: {
                ...pending.metadata,
                provenance: {
                    verification: "source_verified",
                    consolidation: [{ relation: "contradicts", existing_id: "existing-old" }],
                },
            },
        };
        const targetMemory: api.MemoryItem = {
            id: "existing-old",
            content: "The user prefers long answers.",
            status: "active",
            content_available: true,
            metadata: {
                user_id: "u",
                agent_id: "default",
                memory_level: "user",
                memory_type: "fact",
                source: "chat",
                version: 1,
            },
        };
        vi.mocked(api.listMemories).mockResolvedValue({ items: [conflictingPending], total: 1, limit: 20, offset: 0 });
        vi.mocked(api.getMemory).mockImplementation(async (id) =>
            id === "existing-old" ? targetMemory : conflictingPending,
        );
        renderWorkspace();
        fireEvent.click(await screen.findByRole("button", { name: /The user likes concise examples/ }));
        expect((await screen.findAllByText(/contradicts/i)).length).toBeGreaterThanOrEqual(1);
        const inspectButtons = await screen.findAllByRole("button", { name: /Inspect target/i });
        fireEvent.click(inspectButtons[0]!);
        await waitFor(() => expect(api.getMemory).toHaveBeenCalledWith("existing-old", expect.anything()));
        expect((await screen.findAllByText("The user prefers long answers.")).length).toBeGreaterThanOrEqual(1);
        expect(await screen.findByRole("button", { name: "Save correction" })).toBeInTheDocument();
    });
});
