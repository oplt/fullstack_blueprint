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
        {
            id: "first",
            name: "first",
            description: "",
            approved: true,
            executable: true,
            eligible_reason: null,
            input_schema: { type: "object" },
            fingerprint: "abc",
        },
        {
            id: "second",
            name: "second",
            description: "",
            approved: false,
            executable: true,
            eligible_reason: null,
            input_schema: { type: "object" },
            fingerprint: "def",
        },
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

it("shows eligible_reason and disables checking a scope-ineligible tool", () => {
    const client = new QueryClient();
    const ineligible: McpConnection = {
        ...row,
        tools: [
            { ...row.tools[0]!, executable: true, eligible_reason: null },
            { ...row.tools[1]!, executable: false, eligible_reason: "missing provider scopes: issues:read" },
        ],
    };
    render(
        <QueryClientProvider client={client}>
            <McpConnectionDetails owner="owner" connection={ineligible} onChanged={vi.fn()} />
        </QueryClientProvider>,
    );
    expect(screen.getByText(/missing provider scopes: issues:read/)).toBeInTheDocument();
    expect(screen.getByRole("checkbox", { name: "Approve second" })).toHaveAttribute("aria-disabled", "true");
});

it("allows unchecking an approved but scope-ineligible tool", () => {
    const client = new QueryClient();
    const ineligibleButApproved: McpConnection = {
        ...row,
        tools: [
            { ...row.tools[0]!, executable: true, eligible_reason: null },
            {
                ...row.tools[1]!,
                approved: true,
                executable: false,
                eligible_reason: "missing provider scopes: issues:read",
            },
        ],
    };
    const show = (connection: McpConnection) => (
        <QueryClientProvider client={client}>
            <McpConnectionDetails owner="owner" connection={connection} onChanged={vi.fn()} />
        </QueryClientProvider>
    );
    render(show(ineligibleButApproved));
    expect(screen.getByRole("checkbox", { name: "Approve second" })).toBeChecked();
    expect(screen.getByRole("checkbox", { name: "Approve second" })).not.toBeDisabled();
    fireEvent.click(screen.getByRole("checkbox", { name: "Approve second" }));
    expect(screen.getByRole("checkbox", { name: "Approve second" })).not.toBeChecked();
});

it("shows stale catalog and reconnect states as review actions", () => {
    const stale = { ...row, status: "unhealthy", error_code: "stale_catalog" };
    const { rerender } = render(
        <QueryClientProvider client={new QueryClient()}>
            <McpConnectionDetails owner="owner" connection={stale} onChanged={vi.fn()} />
        </QueryClientProvider>,
    );
    expect(screen.getByText("Catalog review required")).toBeInTheDocument();

    rerender(
        <QueryClientProvider client={new QueryClient()}>
            <McpConnectionDetails
                owner="owner"
                connection={{ ...row, status: "unhealthy", error_code: "auth_required" }}
                onChanged={vi.fn()}
            />
        </QueryClientProvider>,
    );
    expect(screen.getByText("Reconnect required")).toBeInTheDocument();
});
