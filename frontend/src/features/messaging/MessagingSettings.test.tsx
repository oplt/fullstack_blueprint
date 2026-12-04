import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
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
        createInstallation: vi.fn(),
        rotateInstallation: vi.fn(),
        revokeInstallation: vi.fn(),
        testInstallation: vi.fn(),
        configureWebhook: vi.fn(),
        inspectWebhook: vi.fn(),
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
            processing_policy_allowed: true,
            local_inference_ready: true,
            oldest_queue_seconds: 12,
            providers: [
                {
                    provider: "telegram",
                    credential_status: "unconfigured",
                    webhook_status: "unknown",
                    linked: false,
                    window_open: null,
                },
            ],
        });
        vi.mocked(messagingApi.currentPair).mockResolvedValue(null);
        vi.mocked(messagingApi.channels).mockResolvedValue([]);
        vi.mocked(messagingApi.messages).mockResolvedValue({ items: [], next_cursor: null });
        vi.mocked(messagingApi.installations).mockResolvedValue([]);
        vi.mocked(messagingApi.configureWebhook).mockResolvedValue({
            callback_url: "https://api.example.test/messaging/webhook",
            status: "configured",
            last_event_at: null,
            error_code: null,
        });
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
        expect(screen.getByText(/Oldest queued message: 12 seconds/)).toBeInTheDocument();
        expect(screen.getByText(/Telegram: credentials unconfigured/)).toBeInTheDocument();
        expect(screen.queryByText("Add provider installation")).not.toBeInTheDocument();
        expect(messagingApi.diagnostics).not.toHaveBeenCalled();
        expect(screen.getByRole("heading", { name: "Telegram" })).toBeInTheDocument();
        expect(screen.getByRole("heading", { name: "WhatsApp" })).toBeInTheDocument();
        expect(screen.getByText("Credentials: unconfigured")).toBeInTheDocument();
        expect(screen.getAllByText("Worker unavailable")).toHaveLength(2);
    });

    it("shows installation management only to administrators", async () => {
        const user = userEvent.setup();
        renderSettings(authValue({ isAdmin: true }));
        expect(await screen.findByRole("region", { name: "Queue diagnostics" })).toBeInTheDocument();
        await user.click(await screen.findByRole("button", { name: "Configure Telegram" }));
        expect(await screen.findByText("Add provider installation")).toBeInTheDocument();
        expect(screen.getAllByRole("dialog")).toHaveLength(1);
        expect(messagingApi.installations).toHaveBeenCalled();
    });

    it("shows repair, window and provider health states on the appropriate cards", async () => {
        vi.mocked(messagingApi.channels).mockResolvedValue([
            {
                provider: "telegram",
                configured: true,
                linked: true,
                address_hint: "••••1234",
                last_inbound_at: null,
                installation_hint: "@support_bot",
            },
            {
                provider: "whatsapp",
                configured: true,
                linked: true,
                window_open: false,
                address_hint: "••••5678",
                last_inbound_at: null,
                installation_hint: "+32470000000",
            },
        ]);
        vi.mocked(messagingApi.health).mockResolvedValue({
            enabled: true,
            worker_healthy: true,
            installations: 2,
            processing_policy_allowed: true,
            providers: [
                { provider: "telegram", credential_status: "unhealthy", webhook_status: "mismatch", linked: true },
                { provider: "whatsapp", credential_status: "healthy", webhook_status: "unknown", linked: true },
            ],
        });
        renderSettings(authValue());
        const telegramCard = screen.getByRole("heading", { name: "Telegram" }).closest("article");
        const whatsappCard = screen.getByRole("heading", { name: "WhatsApp" }).closest("article");
        expect(telegramCard).not.toBeNull();
        expect(whatsappCard).not.toBeNull();
        expect(await within(telegramCard!).findByText("Needs repair")).toBeInTheDocument();
        expect(within(telegramCard!).getByText("Webhook: mismatch")).toBeInTheDocument();
        expect(await within(whatsappCard!).findByText("Window closed")).toBeInTheDocument();
        expect(within(whatsappCard!).getByText("Credentials: healthy")).toBeInTheDocument();
        expect(within(whatsappCard!).getByText("Webhook: unknown")).toBeInTheDocument();
        expect(within(whatsappCard!).getByText("••••5678")).toBeInTheDocument();
    });

    it("lets administrators provision and inspect Telegram webhook health", async () => {
        vi.mocked(messagingApi.installations).mockResolvedValue([
            {
                id: "installation-1",
                provider: "telegram",
                label: "Support bot",
                status: "active",
                health_status: "healthy",
                generation: 1,
                webhook_path: "/messaging/webhooks/telegram/installation-1",
                webhook_secret_configured: true,
                webhook_status: "unknown",
                callback_url: "https://api.example.test/messaging/webhook",
                created_at: "2026-11-30T10:00:00Z",
            },
        ]);
        const user = userEvent.setup();
        renderSettings(authValue({ isAdmin: true }));
        await user.click(await screen.findByRole("button", { name: "Configure Telegram" }));
        await user.click(await screen.findByRole("button", { name: "Provision Telegram webhook" }));
        expect(await screen.findByText(/Provision result: configured/)).toBeInTheDocument();
        expect(messagingApi.configureWebhook).toHaveBeenCalledWith("installation-1");
    });
    it("keeps WhatsApp form state and provider after a failed rotate", async () => {
        vi.mocked(messagingApi.installations).mockResolvedValue([
            {
                id: "installation-wa",
                provider: "whatsapp",
                label: "Support WhatsApp",
                status: "active",
                health_status: "healthy",
                generation: 2,
                webhook_path: "/messaging/webhooks/whatsapp/installation-wa",
                webhook_secret_configured: true,
                webhook_status: "configured",
                callback_url: "https://api.example.test/messaging/webhook",
                remote_account_hint: "+32470000001",
                created_at: "2026-11-30T10:00:00Z",
            },
        ]);
        vi.mocked(messagingApi.rotateInstallation).mockRejectedValue(new Error("rotate failed"));
        const user = userEvent.setup();
        renderSettings(authValue({ isAdmin: true }));
        await user.click(await screen.findByRole("button", { name: "Configure WhatsApp" }));
        await user.click(await screen.findByRole("button", { name: "Rotate" }));
        await user.type(screen.getByLabelText("Access token"), "new-access-token");
        await user.type(screen.getByLabelText("Phone number ID"), "1234567890");
        await user.type(screen.getByLabelText("App secret"), "new-app-secret");
        await user.type(screen.getByLabelText("Verify token"), "new-verify-token");
        await user.type(screen.getByLabelText("Graph API version"), "v21.0");
        await user.type(screen.getByLabelText("Display number"), "+32 470 000 001");
        await user.click(screen.getByRole("checkbox"));
        await user.click(screen.getByRole("button", { name: "Save rotated credentials" }));

        expect(await screen.findByText("rotate failed")).toBeInTheDocument();
        expect(screen.queryByLabelText("Bot token")).not.toBeInTheDocument();
        expect(screen.getByLabelText("Phone number ID")).toHaveValue("1234567890");
        expect(screen.getByLabelText("Access token")).toHaveValue("");
        expect(screen.getByLabelText("App secret")).toHaveValue("");
        expect(screen.getByLabelText("Verify token")).toHaveValue("");
        expect(messagingApi.rotateInstallation).toHaveBeenCalledWith(
            "installation-wa",
            expect.objectContaining({
                expected_generation: 2,
                whatsapp_phone_id: "1234567890",
            }),
        );
        const payload = vi.mocked(messagingApi.rotateInstallation).mock.calls[0]?.[1];
        expect(payload).not.toHaveProperty("telegram_token");
        expect(payload).not.toHaveProperty("telegram_webhook_secret");
    });

    it("offers no credential, webhook or revoke actions for a revoked installation", async () => {
        vi.mocked(messagingApi.installations).mockResolvedValue([
            {
                id: "installation-revoked",
                provider: "telegram",
                label: "Old bot",
                status: "revoked",
                health_status: "unknown",
                generation: 3,
                webhook_path: "/messaging/webhooks/telegram/installation-revoked",
                webhook_secret_configured: false,
                webhook_status: "unknown",
                callback_url: null,
                created_at: "2026-11-30T10:00:00Z",
            },
        ]);
        const user = userEvent.setup();
        renderSettings(authValue({ isAdmin: true }));
        await user.click(await screen.findByRole("button", { name: "Configure Telegram" }));
        expect(await screen.findByText(/installation is revoked/i)).toBeInTheDocument();
        expect(screen.queryByRole("button", { name: "Rotate" })).not.toBeInTheDocument();
        expect(screen.queryByRole("button", { name: "Revoke" })).not.toBeInTheDocument();
        expect(screen.queryByRole("button", { name: "Test credentials" })).not.toBeInTheDocument();
        expect(screen.queryByRole("button", { name: /Provision Telegram webhook/ })).not.toBeInTheDocument();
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
    expect(await screen.findByText("Delivery: Read by recipient")).toBeInTheDocument();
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
