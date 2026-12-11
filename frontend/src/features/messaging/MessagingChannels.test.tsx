import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { messagingApi, type Channel } from "@/api/messaging";
import { queryKeys } from "@/lib/queryKeys";
import { MessagingChannels } from "./MessagingChannels";

vi.mock("@/api/messaging", () => ({
    messagingApi: { channels: vi.fn(), health: vi.fn(), send: vi.fn() },
}));

const channel: Channel = {
    provider: "telegram",
    configured: true,
    linked: true,
    binding_id: "link:1",
    address_hint: "phone A",
    delivery_allowed: true,
};

it("keeps retries on the reviewed binding and clears the draft after relink", async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    vi.mocked(messagingApi.channels).mockResolvedValue([channel]);
    vi.mocked(messagingApi.health).mockResolvedValue({ enabled: true, installations: 1, worker_healthy: true });
    vi.mocked(messagingApi.send).mockRejectedValue(new Error("temporary failure"));
    render(
        <QueryClientProvider client={client}>
            <MessagingChannels userId="owner" />
        </QueryClientProvider>,
    );

    fireEvent.click(await screen.findByRole("button", { name: /Manage Telegram/i }));
    fireEvent.change(screen.getByLabelText("Message to phone A"), { target: { value: "hello" } });
    fireEvent.click(screen.getByRole("button", { name: "Send message" }));
    await waitFor(() => expect(messagingApi.send).toHaveBeenCalledTimes(1));
    const first = vi.mocked(messagingApi.send).mock.calls[0][0];
    expect(first).toMatchObject({ provider: "telegram", binding_id: "link:1", text: "hello" });

    client.setQueryData(queryKeys.messaging.channels("owner"), [
        { ...channel, binding_id: "link:2", address_hint: "phone B" },
    ]);
    expect(await screen.findByLabelText("Message to phone B")).toHaveValue("");
    fireEvent.change(screen.getByLabelText("Message to phone B"), { target: { value: "hello" } });
    fireEvent.click(screen.getByRole("button", { name: "Send message" }));
    await waitFor(() => expect(messagingApi.send).toHaveBeenCalledTimes(2));
    const second = vi.mocked(messagingApi.send).mock.calls[1][0];
    expect(second.binding_id).toBe("link:2");
    expect(second.request_id).not.toBe(first.request_id);
});

it("does not offer send without a confirmed binding", async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    vi.mocked(messagingApi.channels).mockResolvedValue([{ ...channel, binding_id: null }]);
    vi.mocked(messagingApi.health).mockResolvedValue({ enabled: true, installations: 1, worker_healthy: true });
    render(
        <QueryClientProvider client={client}>
            <MessagingChannels userId="owner" />
        </QueryClientProvider>,
    );
    fireEvent.click(await screen.findByRole("button", { name: /Manage Telegram/i }));
    expect(screen.getByRole("button", { name: "Send message" })).toBeDisabled();
});
