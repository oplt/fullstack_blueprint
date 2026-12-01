import { useState } from "react";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import IntegrationsPage from "./IntegrationsPage";
import { usePlatformView } from "./usePlatformView";

vi.mock("./usePlatformView", () => ({ usePlatformView: vi.fn() }));
vi.mock("@/app/AdministrationTabs", () => ({ AdministrationTabs: () => null }));
vi.mock("./PlatformSections", () => ({
    ApiKeysSection: () => <div>Manage API keys</div>,
    BillingSection: () => <div>Manage billing</div>,
    FlagsSection: () => <div>Manage feature flags</div>,
    WebhooksSection: () => <div>Manage webhooks</div>,
}));
vi.mock("@/features/messaging", () => ({ MessagingSettings: () => <div>Manage messaging bridges</div> }));
vi.mock("./mcp/McpConnectionsPanel", () => ({
    default: ({ enabled, view = "connections" }: { enabled: boolean; view?: string }) => (
        <div>{view === "activity" ? "MCP activity" : enabled ? "MCP connections panel" : "MCP disabled catalog"}</div>
    ),
}));

function mockPlatform(
    features: string[] = [],
    enabled = { billing: false, apiKeys: false, webhooks: false, flags: false },
) {
    vi.mocked(usePlatformView).mockReturnValue({
        metadataQuery: {
            isLoading: false,
            data: { module_catalog: [], available_features: features },
            error: null,
            refetch: vi.fn(),
        },
        enabled,
    } as unknown as ReturnType<typeof usePlatformView>);
    const model = vi.mocked(usePlatformView)();
    vi.mocked(usePlatformView).mockImplementation(() => {
        const [activeTab, setActiveTab] = useState("connections");
        const [settingsOpen, setSettingsOpen] = useState(false);
        return { ...model, activeTab, setActiveTab, settingsOpen, setSettingsOpen };
    });
}

function renderPage() {
    return render(
        <MemoryRouter initialEntries={["/admin/integrations"]}>
            <IntegrationsPage />
        </MemoryRouter>,
    );
}

describe("IntegrationsPage", () => {
    beforeEach(() => mockPlatform());

    it("opens Connections by default with the five reference tabs", () => {
        mockPlatform(["mcp"]);
        renderPage();
        expect(screen.getByRole("heading", { name: "Integrations" })).toBeInTheDocument();
        expect(screen.getByRole("tab", { name: "Connections" })).toHaveAttribute("aria-selected", "true");
        expect(screen.getAllByRole("tab")).toHaveLength(5);
        expect(screen.getByText("MCP connections panel")).toBeVisible();
    });

    it("switches to the API keys, Webhooks and Activity views", async () => {
        mockPlatform(["mcp"], { billing: false, apiKeys: true, webhooks: true, flags: false });
        renderPage();
        const user = userEvent.setup();
        await user.click(screen.getByRole("tab", { name: "API keys" }));
        expect(screen.getByText("Manage API keys")).toBeVisible();
        await user.click(screen.getByRole("tab", { name: "Webhooks" }));
        expect(screen.getByText("Manage webhooks")).toBeVisible();
        await user.click(screen.getByRole("tab", { name: "Activity" }));
        expect(screen.getByText("MCP activity")).toBeVisible();
    });

    it("shows Messaging as a first-level tab without a workspace settings popup", async () => {
        mockPlatform(["messaging"], { billing: true, apiKeys: false, webhooks: false, flags: true });
        renderPage();
        const user = userEvent.setup();
        await user.click(screen.getByRole("tab", { name: "Messaging" }));
        expect(screen.getByText("Manage messaging bridges")).toBeVisible();
        expect(screen.queryByRole("button", { name: "Workspace integration settings" })).not.toBeInTheDocument();
        expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
        await user.click(screen.getByRole("button", { name: "Platform settings" }));
        expect(screen.getByRole("dialog", { name: "Platform settings" })).toBeVisible();
        expect(screen.getByText("Manage billing")).toBeVisible();
        expect(screen.getByText("Manage feature flags")).toBeVisible();
        await user.keyboard("{Escape}");
        expect(screen.queryByRole("dialog", { name: "Platform settings" })).not.toBeInTheDocument();
        expect(screen.getByRole("button", { name: "Platform settings" })).toHaveFocus();
    });

    it("keeps the catalog visible when MCP is disabled and gates API keys", async () => {
        renderPage();
        expect(screen.getByText("MCP disabled catalog")).toBeVisible();
        await userEvent.setup().click(screen.getByRole("tab", { name: "API keys" }));
        expect(screen.getByText("API keys are disabled.")).toBeVisible();
        expect(screen.queryByText("Manage API keys")).not.toBeInTheDocument();
    });
});
