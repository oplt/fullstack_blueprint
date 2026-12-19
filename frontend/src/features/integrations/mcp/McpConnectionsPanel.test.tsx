import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it, vi } from "vitest";
import type { McpConnection } from "./api";
import McpConnectionsPanel from "./McpConnectionsPanel";
import { listConnections } from "./api";

vi.mock("@/features/identity/useAuth", () => ({
    useAuth: () => ({ currentUser: { id: "owner" }, isAdmin: false }),
}));
vi.mock("./api", () => ({ listConnections: vi.fn(), listServers: vi.fn(async () => [server]) }));
vi.mock("./McpConnectionDialog", () => ({
    McpConnectionDialog: ({ onCompleted }: { onCompleted: (row: McpConnection) => void }) => (
        <button onClick={() => onCompleted(created)}>Complete connection</button>
    ),
}));
vi.mock("./McpConnectionDetails", () => ({
    McpConnectionDetails: ({ connection }: { connection: McpConnection }) => <p>Managing {connection.id}</p>,
}));

const server = { name: "research", display_name: "Research", host: "example.test", auth: "none" };
const created: McpConnection = {
    id: "created",
    server_name: "research",
    label: "New account",
    status: "connected",
    available: true,
    generation: 1,
    discovered_at: null,
    last_checked_at: null,
    tools: [],
};
const older = { ...created, id: "older", label: "Older account" };

it("opens the connection returned by a successful connect", async () => {
    vi.mocked(listConnections).mockResolvedValueOnce([]).mockResolvedValue([older, created]);
    render(
        <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
            <McpConnectionsPanel />
        </QueryClientProvider>,
    );

    await userEvent.setup().click(await screen.findByRole("button", { name: "Research, Not connected" }));
    await userEvent.setup().click(screen.getByRole("button", { name: "Complete connection" }));
    await waitFor(() => expect(screen.getByText("Managing created")).toBeInTheDocument());
    await userEvent.setup().click(screen.getByRole("button", { name: "Close" }));
    expect(screen.getByRole("button", { name: "Research, New account, No available tools" })).toBeInTheDocument();
});
