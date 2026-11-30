import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { messagingApi } from "@/api/messaging";
import { AuthContext, type AuthContextValue } from "@/features/identity/authContext";
import type { AuthUser } from "@/features/identity/authApi";
import { MessagingSettings } from "./MessagingSettings";

vi.mock("@/api/messaging", () => ({
    messagingApi: {
        health: vi.fn(),
        channels: vi.fn(),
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
        vi.mocked(messagingApi.health).mockResolvedValue({
            enabled: true,
            worker_healthy: false,
            installations: 0,
            degraded_reasons: ["provider_not_configured"],
        });
        vi.mocked(messagingApi.channels).mockResolvedValue([]);
        vi.mocked(messagingApi.messages).mockResolvedValue({ items: [], next_cursor: null });
        vi.mocked(messagingApi.installations).mockResolvedValue([]);
    });

    it("asks anonymous visitors to sign in instead of polling", () => {
        renderSettings(authValue({ currentUser: null, isAuthenticated: false, authStatus: "anonymous" }));
        expect(screen.getByText("Sign in to manage messaging integrations.")).toBeInTheDocument();
        expect(messagingApi.channels).not.toHaveBeenCalled();
    });

    it("shows provider setup state and health without exposing admin credentials", async () => {
        renderSettings(authValue());
        expect(await screen.findByText("No messaging provider configured")).toBeInTheDocument();
        expect(screen.getByText(/Degraded:/)).toBeInTheDocument();
        expect(screen.queryByText("Add provider installation")).not.toBeInTheDocument();
    });

    it("shows installation management only to administrators", async () => {
        renderSettings(authValue({ isAdmin: true }));
        expect(await screen.findByText("Add provider installation")).toBeInTheDocument();
        expect(messagingApi.installations).toHaveBeenCalled();
    });
});
