import { act, render, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, expect, it, vi } from "vitest";
import { messagingApi, type Channel, type PairView } from "@/api/messaging";
import { PairingPanel } from "./PairingPanel";

vi.mock("@/api/messaging", () => ({ messagingApi: { currentPair: vi.fn() } }));

const channel: Channel = {
    provider: "telegram",
    configured: true,
    linked: false,
    delivery_allowed: true,
};

afterEach(() => {
    vi.useRealTimers();
    vi.clearAllMocks();
});

it.each([null, "expired", "cancelled"])("stops recovery polling for %s", async (status) => {
    const pair: PairView | null = status
        ? {
              pair_id: "pair",
              provider: "telegram",
              status: status as PairView["status"],
              expires_at: new Date(Date.now() + 60_000).toISOString(),
          }
        : null;
    vi.mocked(messagingApi.currentPair).mockResolvedValue(pair);
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const view = render(
        <QueryClientProvider client={client}>
            <PairingPanel channel={channel} userId="user" pair={null} onPair={vi.fn()} onDone={vi.fn()} />
        </QueryClientProvider>,
    );
    await waitFor(() => expect(messagingApi.currentPair).toHaveBeenCalledTimes(1));
    vi.useFakeTimers();
    await act(async () => vi.advanceTimersByTimeAsync(10_000));
    expect(messagingApi.currentPair).toHaveBeenCalledTimes(1);
    view.unmount();
});
