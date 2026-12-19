import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import type { ReactNode } from "react";
import { listWebhooksPage, updateWebhook, type WebhookEndpoint } from "./api";
import { useIntegrationsView } from "./useIntegrationsView";

vi.mock("./api", async (importOriginal) => ({
    ...(await importOriginal<typeof import("./api")>()),
    listWebhooksPage: vi.fn(),
    updateWebhook: vi.fn(),
}));
vi.mock("../../lib/notify", () => ({ notify: vi.fn() }));

const hook = (id: string): WebhookEndpoint => ({
    id,
    target_url: "https://example.test/hook",
    description: null,
    is_active: true,
    events: ["platform.test"],
    last_tested_at: null,
    last_response_status: null,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
});

it("restores the page where a webhook toggle began after navigation and failure", async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    vi.mocked(listWebhooksPage).mockImplementation(async (page) => ({
        items: [hook(page === 0 ? "first" : "second")],
        total: 100,
        limit: 50,
        offset: page * 50,
    }));
    let rejectUpdate!: (error: Error) => void;
    vi.mocked(updateWebhook).mockImplementation(
        () =>
            new Promise((_resolve, reject) => {
                rejectUpdate = reject;
            }),
    );
    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={client}>{children}</QueryClientProvider>
    );
    const { result } = renderHook(() => useIntegrationsView(), { wrapper });

    act(() => result.current.setActiveTab("webhooks"));
    await waitFor(() => expect(result.current.webhooksQuery.data?.items[0]?.id).toBe("first"));
    act(() => result.current.toggleWebhookMutation.mutate({ id: "first", is_active: false }));
    await waitFor(() => expect(result.current.webhooksQuery.data?.items[0]?.is_active).toBe(false));
    act(() => result.current.setWebhookPage(1));
    await waitFor(() => expect(result.current.webhooksQuery.data?.items[0]?.id).toBe("second"));

    act(() => rejectUpdate(new Error("request failed")));
    await waitFor(() => expect(result.current.toggleWebhookMutation.isError).toBe(true));
    expect(
        client.getQueryData<{ items: WebhookEndpoint[] }>(["integrations", "webhooks", 0])?.items[0]?.is_active,
    ).toBe(true);
    expect(result.current.webhooksQuery.data?.items[0]?.id).toBe("second");
});
