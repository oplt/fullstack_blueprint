import { useState } from "react";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import IntegrationsPage from "./IntegrationsPage";
import { useIntegrationsView } from "./useIntegrationsView";

vi.mock("./useIntegrationsView", () => ({ useIntegrationsView: vi.fn() }));
vi.mock("@/app/AdministrationTabs", () => ({ AdministrationTabs: () => null }));
vi.mock("./IntegrationsSections", () => ({
    ApiKeysSection: () => <div>Manage API keys</div>,
    WebhooksSection: () => <div>Manage webhooks</div>,
}));
vi.mock("@/features/messaging", () => ({ MessagingSettings: () => <div>Manage messaging bridges</div> }));
vi.mock("./mcp/McpConnectionsPanel", () => ({
    default: ({ view = "connections" }: { view?: string }) => (
        <div>{view === "activity" ? "MCP activity" : "MCP connections panel"}</div>
    ),
}));

function mockIntegrations() {
    vi.mocked(useIntegrationsView).mockReturnValue({} as unknown as ReturnType<typeof useIntegrationsView>);
    const model = vi.mocked(useIntegrationsView)();
    vi.mocked(useIntegrationsView).mockImplementation(() => {
        const [activeTab, setActiveTab] = useState("connections");
        return { ...model, activeTab, setActiveTab };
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
    beforeEach(() => mockIntegrations());

    it("opens Connections by default with the five reference tabs", () => {
        mockIntegrations();
        renderPage();
        expect(screen.getByRole("heading", { name: "Integrations" })).toBeInTheDocument();
        expect(screen.getByRole("tab", { name: "Connections" })).toHaveAttribute("aria-selected", "true");
        expect(screen.getAllByRole("tab")).toHaveLength(5);
        expect(screen.getByText("MCP connections panel")).toBeVisible();
    });

    it("switches to the API keys, Webhooks and Activity views", async () => {
        mockIntegrations();
        renderPage();
        const user = userEvent.setup();
        await user.click(screen.getByRole("tab", { name: "API keys" }));
        expect(screen.getByText("Manage API keys")).toBeVisible();
        await user.click(screen.getByRole("tab", { name: "Webhooks" }));
        expect(screen.getByText("Manage webhooks")).toBeVisible();
        await user.click(screen.getByRole("tab", { name: "Activity" }));
        expect(screen.getByText("MCP activity")).toBeVisible();
    });

    it("shows Messaging as a first-level tab without platform settings", async () => {
        mockIntegrations();
        renderPage();
        const user = userEvent.setup();
        await user.click(screen.getByRole("tab", { name: "Messaging" }));
        expect(screen.getByText("Manage messaging bridges")).toBeVisible();
        expect(screen.queryByRole("button", { name: "Workspace integration settings" })).not.toBeInTheDocument();
        expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
        expect(screen.queryByText("Platform settings")).not.toBeInTheDocument();
    });

    it("keeps integration sections available", async () => {
        renderPage();
        expect(screen.getByText("MCP connections panel")).toBeVisible();
        await userEvent.setup().click(screen.getByRole("tab", { name: "API keys" }));
        expect(screen.getByText("Manage API keys")).toBeVisible();
    });
});
