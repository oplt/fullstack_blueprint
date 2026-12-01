import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { McpConfigurationDialog } from "./McpConfigurationDialog";
import { saveConfiguration, type McpServerConfiguration } from "./api";

vi.mock("./api", () => ({ saveConfiguration: vi.fn() }));
const saved: McpServerConfiguration = {
    name: "github",
    display_name: "GitHub",
    description: "",
    endpoint: "https://api.githubcopilot.com/mcp/readonly",
    enabled: true,
    auth: "bearer",
    transport: "streamable_http",
    read_only_tools: ["search_repositories"],
    capabilities: [],
    setup_url: null,
    revision: "revision-one",
    source: "database",
};

describe("McpConfigurationDialog", () => {
    beforeEach(() => {
        vi.clearAllMocks();
        vi.mocked(saveConfiguration).mockResolvedValue(saved);
    });
    it("prefills a provider and saves a server configuration without a personal secret", async () => {
        const onSaved = vi.fn(async () => {});
        render(
            <McpConfigurationDialog title="GitHub" providerId="github" enabled onClose={vi.fn()} onSaved={onSaved} />,
        );
        expect(screen.getByLabelText("MCP server endpoint")).toHaveValue(saved.endpoint);
        expect(screen.getByLabelText("Server identifier")).toHaveValue("github");
        await userEvent.setup().click(screen.getByRole("button", { name: "Save configuration" }));
        await waitFor(() => expect(onSaved).toHaveBeenCalledWith("github"));
        expect(saveConfiguration).toHaveBeenCalledWith(
            "github",
            expect.objectContaining({
                endpoint: saved.endpoint,
                auth: "bearer",
                expected_revision: null,
            }),
        );
    });
    it("loads an existing configuration and binds the expected revision", async () => {
        render(
            <McpConfigurationDialog
                title="GitHub"
                providerId="github"
                existing={saved}
                enabled
                onClose={vi.fn()}
                onSaved={vi.fn()}
            />,
        );
        expect(screen.getByLabelText("Server identifier")).toHaveAttribute("readonly");
        await userEvent.setup().click(screen.getByRole("button", { name: "Save configuration" }));
        await waitFor(() =>
            expect(saveConfiguration).toHaveBeenCalledWith(
                "github",
                expect.objectContaining({ expected_revision: saved.revision }),
            ),
        );
    });
    it("cannot save while the deployment capability is disabled", () => {
        render(
            <McpConfigurationDialog
                title="GitHub"
                providerId="github"
                enabled={false}
                onClose={vi.fn()}
                onSaved={vi.fn()}
            />,
        );
        expect(screen.getByRole("button", { name: "Save configuration" })).toBeDisabled();
        expect(saveConfiguration).not.toHaveBeenCalled();
    });
});
