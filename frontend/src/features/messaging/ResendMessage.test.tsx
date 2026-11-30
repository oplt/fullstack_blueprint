import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import { messagingApi, type Channel, type Message } from "@/api/messaging";
import { ResendMessage } from "./ResendMessage";

vi.mock("@/api/messaging", () => ({ messagingApi: { send: vi.fn() } }));
const channel: Channel = {
    provider: "telegram",
    linked: true,
    configured: true,
    address_hint: "••••1234",
    installation_id: "account-1",
};
const message: Message = {
    id: "job-1",
    installation_id: "account-1",
    provider: "telegram",
    direction: "outbound",
    status: "uncertain",
    text: "Approved text",
    reply: null,
    error: null,
    created_at: "2026-11-30T00:00:00Z",
};

function show(selected = channel) {
    return render(
        <QueryClientProvider client={new QueryClient({ defaultOptions: { mutations: { retry: false } } })}>
            <ResendMessage channel={selected} message={message} userId="owner" />
        </QueryClientProvider>,
    );
}

beforeEach(() => vi.clearAllMocks());

it("requires review and explicit confirmation, preserving the retry request ID", async () => {
    vi.mocked(messagingApi.send).mockRejectedValueOnce(new Error("Temporary failure")).mockResolvedValueOnce(message);
    show();
    fireEvent.click(screen.getByRole("button", { name: "Review resend" }));
    expect(messagingApi.send).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Confirm new delivery" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Temporary failure");
    fireEvent.click(screen.getByRole("button", { name: "Confirm new delivery" }));
    expect(await screen.findByRole("status")).toHaveTextContent("New message queued.");
    const calls = vi.mocked(messagingApi.send).mock.calls;
    expect(calls).toHaveLength(2);
    expect(calls[0][2]).toBe(calls[1][2]);
});

it("cannot resend through a different provider account", () => {
    show({ ...channel, installation_id: "account-2" });
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
    expect(messagingApi.send).not.toHaveBeenCalled();
});
