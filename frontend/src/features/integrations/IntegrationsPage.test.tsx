import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import IntegrationsPage from "./IntegrationsPage";
import { usePlatformView } from "./usePlatformView";

vi.mock("./usePlatformView", () => ({ usePlatformView: vi.fn() }));
vi.mock("./PlatformSections", () => ({
    ApiKeysSection: () => null,
    BillingSection: () => null,
    FlagsSection: () => null,
    WebhooksSection: () => null,
}));
vi.mock("./mcp/McpConnectionsPanel", () => ({ default: () => <div>MCP connections panel</div> }));

describe("IntegrationsPage", () => {
    beforeEach(() => {
        vi.mocked(usePlatformView).mockReturnValue({
            metadataQuery: {
                isLoading: false,
                data: { module_catalog: [], available_features: [] },
                error: null,
                refetch: vi.fn(),
            },
            enabled: { billing: false, apiKeys: false, webhooks: false, flags: false },
            subscriptionQuery: { data: undefined, isLoading: false },
            apiKeysQuery: { data: [], isLoading: false },
            webhooksQuery: { data: [], isLoading: false },
            flagsQuery: { data: [], isLoading: false },
        } as unknown as ReturnType<typeof usePlatformView>);
    });

    it("shows messaging without exposing disabled platform modules", () => {
        vi.mocked(usePlatformView).mockReturnValue({
            metadataQuery: {
                isLoading: false,
                data: { module_catalog: [], available_features: ["messaging"] },
                error: null,
                refetch: vi.fn(),
            },
            enabled: { billing: false, apiKeys: false, webhooks: false, flags: false },
            subscriptionQuery: { data: undefined, isLoading: false },
            apiKeysQuery: { data: [], isLoading: false },
            webhooksQuery: { data: [], isLoading: false },
            flagsQuery: { data: [], isLoading: false },
        } as unknown as ReturnType<typeof usePlatformView>);
        render(
            <MemoryRouter initialEntries={["/platform"]}>
                <IntegrationsPage />
            </MemoryRouter>,
        );

        expect(screen.getByText("Sign in to manage messaging integrations.")).toBeInTheDocument();
        expect(screen.queryByText("Current plan")).not.toBeInTheDocument();
    });

    it("shows MCP even when the optional capability is disabled", () => {
        render(
            <MemoryRouter initialEntries={["/platform"]}>
                <IntegrationsPage />
            </MemoryRouter>,
        );

        expect(screen.getByText("AI connections (MCP)")).toBeInTheDocument();
        expect(screen.getByText(/enable AI_MCP_ENABLED/i)).toBeInTheDocument();
        expect(screen.queryByText("MCP connections panel")).not.toBeInTheDocument();
    });
});
