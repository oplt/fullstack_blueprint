import { act, renderHook, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { PropsWithChildren } from "react";
import { describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
    upload: vi.fn(),
    index: vi.fn(),
    job: vi.fn(),
}));
vi.mock("./api", () => ({
    uploadRagDocument: mocks.upload,
    indexRagDocument: mocks.index,
    getRagIngestionJob: mocks.job,
    listRagDocuments: vi.fn().mockResolvedValue({ items: [], total: 0 }),
    listRagChunks: vi.fn(),
    getRagDocument: vi.fn(),
    listRagQueries: vi.fn(),
    deleteRagDocument: vi.fn(),
    askRag: vi.fn(),
}));
vi.mock("../projects/hooks", () => ({
    useProjectsQuery: () => ({ enabled: false, query: { data: { items: [] } } }),
}));
vi.mock("../../lib/notify", () => ({ notify: vi.fn() }));

import { useRagWorkspace } from "./useRagWorkspace";

function job(id: string, status: string) {
    return {
        id,
        document_id: "document",
        user_id: "user",
        project_id: null,
        status,
        error_message: status === "failed" ? "Indexing failed" : null,
        started_at: null,
        finished_at: null,
        created_at: new Date().toISOString(),
    };
}

describe("useRagWorkspace jobs", () => {
    it("keeps a failed job visible for retry and hides it after a newer completion", async () => {
        vi.clearAllMocks();
        mocks.upload.mockResolvedValue({ document: { id: "document" }, ingestion_job: job("first", "pending") });
        mocks.index.mockResolvedValue(job("second", "pending"));
        mocks.job.mockImplementation((id: string) => Promise.resolve(job(id, id === "first" ? "failed" : "completed")));
        const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
        const wrapper = ({ children }: PropsWithChildren) => (
            <QueryClientProvider client={client}>{children}</QueryClientProvider>
        );
        const { result } = renderHook(() => useRagWorkspace("documents", vi.fn()), { wrapper });
        const jobStatuses = () => result.current.trackedJobs.map((item) => item.status);
        const file = new File(["text"], "document.txt", { type: "text/plain" });
        await act(async () => {
            await result.current.uploadMutation.mutateAsync({ file });
        });
        await waitFor(() => expect(jobStatuses()).toEqual(["failed"]));
        act(() => result.current.selectProject("other-project"));
        expect(result.current.trackedJobs).toEqual([]);
        act(() => result.current.selectProject(""));
        expect(jobStatuses()).toEqual(["failed"]);
        await act(async () => {
            await result.current.indexMutation.mutateAsync("document");
        });
        await waitFor(() => expect(result.current.trackedJobs).toEqual([]));
        client.clear();
    });
});
