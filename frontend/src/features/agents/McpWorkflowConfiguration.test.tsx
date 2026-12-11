import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it, vi } from "vitest";
import { McpWorkflowConfiguration } from "./McpWorkflowConfiguration";

const { apiFetch } = vi.hoisted(() => ({ apiFetch: vi.fn() }));
vi.mock("@/lib/api", () => ({ apiFetch, ApiError: Error }));
vi.mock("@/api/mcpConnections", () => ({
    listMcpConnections: vi.fn().mockResolvedValue([
        {
            id: "c1",
            server_name: "reference",
            available: true,
            status: "connected",
            tools: [
                {
                    id: "mcp_approved",
                    name: "search",
                    fingerprint: "reviewed",
                    approved: true,
                    executable: true,
                    eligible_reason: null,
                },
                {
                    id: "mcp_unapproved",
                    name: "unapproved",
                    fingerprint: "hidden",
                    approved: false,
                    executable: true,
                    eligible_reason: null,
                },
            ],
        },
    ]),
}));

it("saves only approved tools with their reviewed fingerprints", async () => {
    apiFetch.mockImplementation((_path, options) =>
        options?.method === "POST" ? Promise.resolve({ id: "definition" }) : Promise.resolve([]),
    );
    const user = userEvent.setup();
    render(
        <QueryClientProvider client={new QueryClient()}>
            <McpWorkflowConfiguration owner="owner" />
        </QueryClientProvider>,
    );
    await screen.findByRole("option", { name: "reference" });
    await user.selectOptions(screen.getByLabelText("MCP account"), "c1");
    expect(screen.queryByRole("checkbox", { name: /unapproved/ })).toBeNull();
    await user.click(screen.getByRole("checkbox", { name: /search/ }));
    await user.type(screen.getByLabelText("Workflow name"), "Personal search");
    await user.type(screen.getByLabelText("Tool-capable model"), "test-model");
    await user.click(screen.getByRole("button", { name: "Save MCP workflow" }));
    await waitFor(() => {
        const call = apiFetch.mock.calls.find(([, options]) => options?.method === "POST");
        expect(call?.[0]).toBe("/agent/definitions");
        expect(JSON.parse(call?.[1].body)).toMatchObject({
            tool_ids: ["mcp_approved"],
            reviewed_mcp_fingerprints: { mcp_approved: "reviewed" },
        });
    });
});
