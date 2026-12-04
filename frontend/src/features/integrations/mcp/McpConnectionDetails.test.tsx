import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import type { McpConnection } from "./api";
import { McpConnectionDetails } from "./McpConnectionDetails";

vi.mock("./api", () => ({ discover: vi.fn(), disconnect: vi.fn(), setConsent: vi.fn(), testConnection: vi.fn() }));
const row: McpConnection = {
    id: "connection",
    server_name: "server",
    available: true,
    status: "connected",
    generation: 1,
    discovered_at: null,
    last_checked_at: null,
    tools: [
        { id: "first", name: "first", description: "", approved: true, input_schema: { type: "object" }, fingerprint: "abc" },
        { id: "second", name: "second", description: "", approved: false, input_schema: { type: "object" }, fingerprint: "def" },
    ],
};

it("shows the reviewed schema and fingerprint before approval", () => {
    render(
        <QueryClientProvider client={new QueryClient()}>
            <McpConnectionDetails owner="owner" connection={row} onChanged={vi.fn()} />
        </QueryClientProvider>,
    );
    fireEvent.click(screen.getAllByText("Review arguments and revision")[0]);
    expect(screen.getByText(/Fingerprint abc/)).toBeInTheDocument();
    expect(screen.getAllByText(/"type": "object"/).length).toBeGreaterThan(0);
});

it("preserves a dirty consent draft and requires conflict review after a revision change", () => {
    const client = new QueryClient();
    const show = (connection: McpConnection) => (
        <QueryClientProvider client={client}>
            <McpConnectionDetails owner="owner" connection={connection} onChanged={vi.fn()} />
        </QueryClientProvider>
    );
    const view = render(show(row));
    fireEvent.click(screen.getByRole("checkbox", { name: "Approve second" }));
    view.rerender(show({ ...row, generation: 2 }));
    expect(screen.getByRole("checkbox", { name: "Approve second" })).toBeChecked();
    expect(screen.getByText(/Review your draft against the latest catalog/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Save approvals" })).toBeDisabled();
});

it("compares consent as a set", () => {
    const client = new QueryClient();
    const initial = { ...row, tools: row.tools.map((tool) => ({ ...tool, approved: true })) };
    const show = (connection: McpConnection) => (
        <QueryClientProvider client={client}>
            <McpConnectionDetails owner="owner" connection={connection} onChanged={vi.fn()} />
        </QueryClientProvider>
    );
    const view = render(show(initial));
    view.rerender(show({ ...initial, tools: [...initial.tools].reverse() }));
    expect(screen.queryByRole("button", { name: "Save approvals" })).not.toBeInTheDocument();
});

it("uses the current revision for edits after a clean draft is refreshed", () => {
    const client = new QueryClient();
    const show = (connection: McpConnection) => (
        <QueryClientProvider client={client}>
            <McpConnectionDetails owner="owner" connection={connection} onChanged={vi.fn()} />
        </QueryClientProvider>
    );
    const view = render(show(row));
    fireEvent.click(screen.getByRole("checkbox", { name: "Approve second" }));
    fireEvent.click(screen.getByRole("checkbox", { name: "Approve second" }));
    view.rerender(show({ ...row, generation: 2 }));
    fireEvent.click(screen.getByRole("checkbox", { name: "Approve second" }));
    expect(screen.getByRole("button", { name: "Save approvals" })).toBeEnabled();
    expect(screen.queryByText(/Review your draft against the latest catalog/)).not.toBeInTheDocument();
});
