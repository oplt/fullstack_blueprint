import { act, renderHook } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { expect, it, vi } from "vitest";

import { queryKeys } from "@/lib/queryKeys";
import { useMeetingActions } from "./useMeetingActions";

const mocks = vi.hoisted(() => ({
    execute: vi.fn(async () => ({ executed: [{ id: "task-action" }], skipped: [], failed: [] })),
}));
vi.mock("./api", () => ({ executeMeetingActions: mocks.execute }));

it("refreshes project task data after confirmed execution", async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const invalidate = vi.spyOn(client, "invalidateQueries");
    const { result, unmount } = renderHook(() => useMeetingActions("meeting"), {
        wrapper: ({ children }: { children: ReactNode }) => (
            <QueryClientProvider client={client}>{children}</QueryClientProvider>
        ),
    });
    await act(async () => {
        await result.current.execute.mutateAsync({
            actionIds: ["task-action"],
            revisions: { "task-action": 1 },
            idempotencyKey: "request-key",
        });
    });
    expect(invalidate).toHaveBeenCalledWith({ queryKey: queryKeys.projects.all });
    expect(invalidate).toHaveBeenCalledWith({ queryKey: queryKeys.meetings.all });
    expect(invalidate).toHaveBeenCalledTimes(2);
    unmount();
    client.clear();
});
