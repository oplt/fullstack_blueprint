import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { messagingApi } from "@/api/messaging";
import { AuthContext, type AuthContextValue } from "@/features/identity/authContext";
import type { AuthUser } from "@/features/identity/authApi";
import { MessagingSettings } from "./MessagingSettings";

vi.mock("@/api/messaging", () => ({
    messagingApi: {
        diagnostics: vi.fn(),
        health: vi.fn(),
        readiness: vi.fn(),
        testReadiness: vi.fn(),
        channels: vi.fn(),
        currentPair: vi.fn(),
        messages: vi.fn(),
        installations: vi.fn(),
    },
}));

const user = { id: "user-1", email: "user@example.com", full_name: "User" } as unknown as AuthUser;

function authValue(overrides: Partial<AuthContextValue> = {}): AuthContextValue {
    return {
        isReady: true,
        authStatus: "authenticated",
        isAuthenticated: true,
        isAdmin: false,
        isMfaEnabled: false,
        currentUser: user,
        logout: async () => undefined,
        setAuthenticated: () => undefined,
        retryAuth: async () => undefined,
        ...overrides,
    };
}

function renderSettings(value: AuthContextValue) {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    return render(
        <QueryClientProvider client={client}>
            <AuthContext.Provider value={value}>
                <MessagingSettings />
            </AuthContext.Provider>
        </QueryClientProvider>,
    );
}

describe("MessagingSettings", () => {
    beforeEach(() => {
        vi.clearAllMocks();
        vi.mocked(messagingApi.diagnostics).mockResolvedValue({
            counts: [],
            failures_last_24_hours: [],
            oldest_queued_seconds: 0,
        });
        vi.mocked(messagingApi.readiness).mockResolvedValue([]);
        vi.mocked(messagingApi.health).mockResolvedValue({
            enabled: true,
            worker_healthy: false,
            installations: 0,
            degraded_reasons: ["provider_not_configured"],
        });
        vi.mocked(messagingApi.currentPair).mockResolvedValue(null);
        vi.mocked(messagingApi.channels).mockResolvedValue([]);
        vi.mocked(messagingApi.messages).mockResolvedValue({ items: [], next_cursor: null });
        vi.mocked(messagingApi.installations).mockResolvedValue([]);
    });

    it("asks anonymous visitors to sign in instead of polling", () => {
        renderSettings(authValue({ currentUser: null, isAuthenticated: false, authStatus: "anonymous" }));
        expect(screen.getByText("Sign in to manage messaging integrations.")).toBeInTheDocument();
        expect(messagingApi.channels).not.toHaveBeenCalled();
        expect(messagingApi.diagnostics).not.toHaveBeenCalled();
    });

    it("shows provider setup state and health without exposing admin credentials", async () => {
        renderSettings(authValue());
        expect(await screen.findByText("No messaging provider configured")).toBeInTheDocument();
        expect(screen.getByText(/Degraded:/)).toBeInTheDocument();
        expect(screen.queryByText("Add provider installation")).not.toBeInTheDocument();
        expect(messagingApi.diagnostics).not.toHaveBeenCalled();
    });

    it("shows installation management only to administrators", async () => {
        const user = userEvent.setup();
        renderSettings(authValue({ isAdmin: true }));
        expect(await screen.findByRole("region", { name: "Queue diagnostics" })).toBeInTheDocument();
        await user.click(await screen.findByRole("button", { name: "Configure Telegram" }));
        expect(await screen.findByText("Add provider installation")).toBeInTheDocument();
        expect(messagingApi.installations).toHaveBeenCalled();
    });
});

it("renders late receipt status even when no jobs are pending", async () => {
    vi.mocked(messagingApi.messages).mockResolvedValue({
        items: [
            {
                id: "message-1",
                provider: "whatsapp",
                direction: "outbound",
                status: "accepted",
                text: "hello",
                reply: null,
                error: null,
                delivery_status: "read",
                provider_message_id: "wamid.1",
                created_at: "2026-11-30T10:00:00Z",
                provider_accepted_at: "2026-11-30T10:00:01Z",
                delivered_at: "2026-11-30T10:00:02Z",
            },
        ],
        next_cursor: null,
    });
    renderSettings(authValue());
    expect(await screen.findByText("Delivery: read")).toBeInTheDocument();
    expect(screen.getByText(/Delivered:/)).toBeInTheDocument();
});

it("disables free-form sending when the WhatsApp window is closed", async () => {
    vi.mocked(messagingApi.channels).mockResolvedValue([
        {
            provider: "whatsapp",
            configured: true,
            linked: true,
            window_open: false,
            address_hint: "••••0000",
            last_inbound_at: null,
            installation_hint: null,
        },
    ]);
    const user = userEvent.setup();
    renderSettings(authValue());
    await user.click(await screen.findByRole("button", { name: "Manage WhatsApp" }));
    expect(await screen.findByRole("button", { name: "Send message" })).toBeDisabled();
});
