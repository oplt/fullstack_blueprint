import { render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({ available: true }));
vi.mock("@/features/identity/authContext", () => ({ useAuth: () => ({ isAuthenticated: true }) }));
vi.mock("@/app/configuration", () => ({ useApplicationConfiguration: () => ({}) }));
vi.mock("@/features/capabilities/hooks", () => ({ useCapabilityAvailability: () => ({ data: null }) }));
vi.mock("@/features/integrations/mcp/api", () => ({ listConnections: vi.fn().mockResolvedValue([]) }));
vi.mock("@/lib/capabilities", () => ({
    capabilityAvailability: () => ({ available: mocks.available, reasons: [] }),
    serverStateFromCapabilityAvailability: () => ({}),
}));

import { AiAssistantProvider } from "./AiAssistantContext.tsx";
import { AiAssistantHost } from "./AiAssistantHost.tsx";
import { AiConversationsProvider } from "./conversationStore.tsx";

function renderHost(path = "/dashboard") {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    return render(
        <QueryClientProvider client={client}>
            <MemoryRouter initialEntries={[path]}>
                <AiAssistantProvider>
                    <AiConversationsProvider>
                        <AiAssistantHost />
                    </AiConversationsProvider>
                </AiAssistantProvider>
            </MemoryRouter>
        </QueryClientProvider>,
    );
}

describe("AiAssistantHost", () => {
    beforeEach(() => {
        mocks.available = true;
    });

    it("shows the global bottom-left launcher when AI is available", async () => {
        renderHost();
        const launcher = screen.getByRole("button", { name: "Open AI Assistant" });
        const panel = screen.getByLabelText("AI Assistant panel");
        expect(launcher).toBeInTheDocument();
        expect(panel).toHaveAttribute("hidden");
        await userEvent.click(launcher);
        await waitFor(() => expect(panel).not.toHaveAttribute("hidden"));
        expect(panel).toHaveAttribute("data-presentation", "floating");
        expect(screen.getByRole("button", { name: "Minimize AI Assistant" })).toBe(launcher);
        await userEvent.click(launcher);
        await waitFor(() => expect(panel).toHaveAttribute("hidden"));
    });

    it("supports docked and fullscreen modes", async () => {
        renderHost();
        const panel = screen.getByLabelText("AI Assistant panel");
        await userEvent.click(screen.getByRole("button", { name: "Open AI Assistant" }));
        await waitFor(() => expect(panel).not.toHaveAttribute("hidden"));
        await userEvent.click(await screen.findByRole("button", { name: "Dock assistant" }));
        await waitFor(() => expect(panel).toHaveAttribute("data-presentation", "docked"));
        await userEvent.click(screen.getByRole("button", { name: "Open fullscreen" }));
        await waitFor(() => expect(panel).toHaveAttribute("data-presentation", "fullscreen"));
        await userEvent.click(screen.getByRole("button", { name: "Exit fullscreen" }));
        await waitFor(() => expect(panel).toHaveAttribute("data-presentation", "floating"));
    });

    it("does not embed the assistant inside AI Studio routes", async () => {
        renderHost("/ai");
        const panel = screen.getByLabelText("AI Assistant panel");
        expect(panel).toHaveAttribute("hidden");
        const toggle = screen.getByRole("button", { name: "Open AI Assistant" });
        await userEvent.click(toggle);
        await waitFor(() => expect(panel).not.toHaveAttribute("hidden"));
        expect(panel).toHaveAttribute("data-presentation", "floating");
    });

    it("does not mount assistant UI when AI is disabled", () => {
        mocks.available = false;
        renderHost();
        expect(screen.queryByRole("button", { name: "Open AI Assistant" })).toBeNull();
    });
});
