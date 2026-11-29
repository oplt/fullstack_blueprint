import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({ available: true }));
vi.mock("@/features/identity/authContext", () => ({ useAuth: () => ({ isAuthenticated: true }) }));
vi.mock("@/app/configuration", () => ({ useApplicationConfiguration: () => ({}) }));
vi.mock("@/features/platform/hooks", () => ({ usePlatformMetadata: () => ({ data: null }) }));
vi.mock("@/lib/capabilities", () => ({
    capabilityAvailability: () => ({ available: mocks.available, reasons: [] }),
    serverStateFromPlatformMetadata: () => ({}),
}));

import { AiAssistantProvider } from "./AiAssistantContext.tsx";
import { AiAssistantHost } from "./AiAssistantHost.tsx";

function renderHost(path = "/dashboard") {
    return render(
        <MemoryRouter initialEntries={[path]}>
            <AiAssistantProvider>
                <AiAssistantHost />
            </AiAssistantProvider>
        </MemoryRouter>,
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
        expect(panel).not.toHaveAttribute("hidden");
        expect(screen.getByRole("button", { name: "Minimize AI Assistant" })).toBe(launcher);
        await userEvent.click(launcher);
        expect(panel).toHaveAttribute("hidden");
    });

    it("presents the same single workspace inline on /ai", async () => {
        renderHost("/ai");
        const headings = await screen.findAllByRole("heading", { name: "AI Assistant" });
        expect(headings).toHaveLength(1);
        const toggle = screen.getByRole("button", { name: "Minimize AI Assistant" });
        const panel = screen.getByLabelText("AI Assistant panel");
        expect(panel).not.toHaveAttribute("hidden");
        await userEvent.click(toggle);
        expect(panel).toHaveAttribute("hidden");
    });

    it("does not mount assistant UI when AI is disabled", () => {
        mocks.available = false;
        renderHost();
        expect(screen.queryByRole("button", { name: "Open AI Assistant" })).toBeNull();
    });
});
