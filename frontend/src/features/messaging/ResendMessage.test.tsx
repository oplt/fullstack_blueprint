import { render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { expect, it, vi } from "vitest";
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

it("fails closed until a dedicated binding-safe resend endpoint exists", () => {
    show();
    expect(screen.getByText(/history-based resend are unavailable/i)).toBeInTheDocument();
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
    expect(messagingApi.send).not.toHaveBeenCalled();
});

it("does not expose resend through a different provider account", () => {
    show({ ...channel, installation_id: "account-2" });
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
    expect(messagingApi.send).not.toHaveBeenCalled();
});
