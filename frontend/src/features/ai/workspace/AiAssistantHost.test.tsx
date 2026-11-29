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
        expect(launcher).toBeInTheDocument();
        await userEvent.click(launcher);
        expect(launcher).not.toBeInTheDocument();
    });

    it("presents the same single workspace inline on /ai", async () => {
        renderHost("/ai");
        const headings = await screen.findAllByRole("heading", { name: "AI Assistant" });
        expect(headings).toHaveLength(1);
        expect(screen.queryByRole("button", { name: "Open AI Assistant" })).toBeNull();
    });

    it("does not mount assistant UI when AI is disabled", () => {
        mocks.available = false;
        renderHost();
        expect(screen.queryByRole("button", { name: "Open AI Assistant" })).toBeNull();
    });
});
