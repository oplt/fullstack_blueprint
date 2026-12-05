import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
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
    window_open: true,
    delivery_allowed: true,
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
const enabledHealth = {
    enabled: true,
    installations: 1,
    worker_healthy: true,
    resend_enabled: true,
    cancel_enabled: true,
};

type Options = { message?: Message; channel?: Channel; userId?: string };

function renderResend(options: Options = {}) {
    const client = new QueryClient({ defaultOptions: { mutations: { retry: false } } });
    function element(next: Options) {
        return (
            <QueryClientProvider client={client}>
                <ResendMessage
                    channel={next.channel ?? channel}
                    message={next.message ?? message}
                    userId={next.userId ?? "owner"}
                />
            </QueryClientProvider>
        );
    }
    const result = render(element(options));
    return {
        ...result,
        rerenderWith: (next: Options) => result.rerender(element(next)),
    };
}

async function openAndConfirm(user: ReturnType<typeof userEvent.setup>) {
    await user.click(await screen.findByRole("button", { name: /resend explicitly/i }));
    await user.click(screen.getByRole("checkbox"));
    await user.click(screen.getByRole("button", { name: /confirm resend/i }));
}

beforeEach(() => {
    vi.mocked(messagingApi.health).mockResolvedValue(enabledHealth);
    vi.mocked(messagingApi.resend).mockReset();
});

it("fails closed when manual resend is disabled", async () => {
    vi.mocked(messagingApi.health).mockResolvedValue({
        ...enabledHealth,
        resend_enabled: false,
    });
    renderResend();
    expect(await screen.findByText(/manual resend is disabled/i)).toBeInTheDocument();
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
    expect(messagingApi.resend).not.toHaveBeenCalled();
});

it("does not expose resend for an inbound message", async () => {
    renderResend({ message: { ...message, direction: "inbound" } });
    expect(screen.queryByText(/manual resend is disabled/i)).not.toBeInTheDocument();
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
});

it.each([
    ["the binding changed", { binding_id: "link-9:0" }],
    ["the installation was relinked", { installation_id: "account-2" }],
    ["the link is inactive", { linked: false }],
    ["the channel is unconfigured", { configured: false }],
    ["the window is closed", { window_open: false }],
    ["delivery is policy-blocked", { delivery_allowed: false }],
] as Array<[string, Partial<Channel>]>)("fails closed when %s", async (_label, overrides) => {
    renderResend({ channel: { ...channel, ...overrides } });
    expect(await screen.findByText(/manual resend is disabled/i)).toBeInTheDocument();
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
});

it("offers an explicit binding-bound resend without calling it automatically", async () => {
    renderResend();
    expect(await screen.findByRole("button", { name: /resend explicitly/i })).toBeInTheDocument();
    expect(messagingApi.resend).not.toHaveBeenCalled();
});

it("reuses the same request ID after a lost response and dialog reopen", async () => {
    const user = userEvent.setup();
    vi.mocked(messagingApi.resend).mockRejectedValueOnce(new Error("response lost")).mockResolvedValueOnce(message);
    renderResend();

    await openAndConfirm(user);
    expect(await screen.findByRole("alert")).toHaveTextContent("response lost");

    // Closing resets the acknowledgement but must retain the unresolved request.
    await user.click(screen.getByRole("button", { name: /cancel/i }));
    await user.click(await screen.findByRole("button", { name: /resend explicitly/i }));
    await user.click(screen.getByRole("checkbox"));
    await user.click(screen.getByRole("button", { name: /confirm resend/i }));

    await waitFor(() => expect(messagingApi.resend).toHaveBeenCalledTimes(2));
    const first = vi.mocked(messagingApi.resend).mock.calls[0][1];
    const second = vi.mocked(messagingApi.resend).mock.calls[1][1];
    expect(second.request_id).toBe(first.request_id);
    expect(second.binding_id).toBe(message.binding_id);
});

it("clears the request ID only after confirmed success", async () => {
    const user = userEvent.setup();
    vi.mocked(messagingApi.resend).mockResolvedValue(message);
    renderResend();

    await openAndConfirm(user);
    await waitFor(() => expect(screen.queryByRole("checkbox")).not.toBeInTheDocument());

    await user.click(await screen.findByRole("button", { name: /resend explicitly/i }));
    await user.click(screen.getByRole("checkbox"));
    await user.click(screen.getByRole("button", { name: /confirm resend/i }));

    await waitFor(() => expect(messagingApi.resend).toHaveBeenCalledTimes(2));
    const first = vi.mocked(messagingApi.resend).mock.calls[0][1];
    const second = vi.mocked(messagingApi.resend).mock.calls[1][1];
    expect(second.request_id).not.toBe(first.request_id);
});

it("allocates a new request ID when the action scope changes", async () => {
    const user = userEvent.setup();
    vi.mocked(messagingApi.resend).mockRejectedValueOnce(new Error("response lost"));
    const view = renderResend();

    await openAndConfirm(user);
    expect(await screen.findByRole("alert")).toHaveTextContent("response lost");
    await user.click(screen.getByRole("button", { name: /cancel/i }));

    vi.mocked(messagingApi.resend).mockResolvedValueOnce(message);
    view.rerenderWith({ message: { ...message, id: "job-2" } });
    await user.click(await screen.findByRole("button", { name: /resend explicitly/i }));
    await user.click(screen.getByRole("checkbox"));
    await user.click(screen.getByRole("button", { name: /confirm resend/i }));

    await waitFor(() => expect(messagingApi.resend).toHaveBeenCalledTimes(2));
    const first = vi.mocked(messagingApi.resend).mock.calls[0][1];
    const second = vi.mocked(messagingApi.resend).mock.calls[1][1];
    expect(second.request_id).not.toBe(first.request_id);
});

it("guards against double submit while a resend is pending", async () => {
    const user = userEvent.setup();
    let resolve: (value: Message) => void = () => undefined;
    const pending = new Promise<Message>((done) => {
        resolve = done;
    });
    vi.mocked(messagingApi.resend).mockReturnValue(pending);
    renderResend();

    await user.click(await screen.findByRole("button", { name: /resend explicitly/i }));
    await user.click(screen.getByRole("checkbox"));
    const confirm = screen.getByRole("button", { name: /confirm resend/i });
    fireEvent.click(confirm);
    fireEvent.click(confirm);

    await waitFor(() => expect(messagingApi.resend).toHaveBeenCalledTimes(1));
    expect(confirm).toBeDisabled();
    resolve(message);
});
