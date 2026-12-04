import { render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, expect, it, vi } from "vitest";
import { messagingApi, type Channel, type Message } from "@/api/messaging";
import { ResendMessage } from "./ResendMessage";

vi.mock("@/api/messaging", () => ({
    messagingApi: { health: vi.fn(), resend: vi.fn(), cancel: vi.fn() },
}));

const channel: Channel = {
    provider: "telegram",
    linked: true,
    configured: true,
    binding_id: "link-1:0",
    address_hint: "••••1234",
    installation_id: "account-1",
};
const message: Message = {
    id: "job-1",
    installation_id: "account-1",
    binding_id: "link-1:0",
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

beforeEach(() => {
    vi.mocked(messagingApi.health).mockResolvedValue({
        enabled: true,
        installations: 1,
        worker_healthy: true,
        resend_enabled: false,
        cancel_enabled: false,
    });
});

it("fails closed when manual resend is disabled", async () => {
    show();
    expect(await screen.findByText(/manual resend is disabled/i)).toBeInTheDocument();
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
    expect(messagingApi.resend).not.toHaveBeenCalled();
});

it("does not expose resend through a different provider account", async () => {
    vi.mocked(messagingApi.health).mockResolvedValue({
        enabled: true,
        installations: 1,
        worker_healthy: true,
        resend_enabled: true,
        cancel_enabled: true,
    });
    show({ ...channel, installation_id: "account-2" });
    expect(await screen.findByText(/manual resend is disabled/i)).toBeInTheDocument();
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
});

it("offers an explicit binding-bound resend without calling it automatically", async () => {
    vi.mocked(messagingApi.health).mockResolvedValue({
        enabled: true,
        installations: 1,
        worker_healthy: true,
        resend_enabled: true,
        cancel_enabled: true,
    });
    show();
    expect(await screen.findByRole("button", { name: /resend explicitly/i })).toBeInTheDocument();
    expect(messagingApi.resend).not.toHaveBeenCalled();
});
