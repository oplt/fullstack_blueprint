import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import type { McpConnection } from "./api";
import { McpAccountActivity } from "./McpAccountActivity";

vi.mock("./McpActivityLog", () => ({ McpActivityLog: ({ id }: { id: string }) => <p>Activity for {id}</p> }));

it("distinguishes accounts on the same server by their labels", () => {
    const connections = [
        { id: "first", server_name: "shared", status: "connected", label: "Work" },
        { id: "second", server_name: "shared", status: "connected", label: "Personal" },
    ] as McpConnection[];
    render(
        <QueryClientProvider client={new QueryClient()}>
            <McpAccountActivity
                owner="owner"
                connections={connections}
                servers={[{ name: "shared", display_name: "Shared", host: "example.test", auth: "none" }]}
            />
        </QueryClientProvider>,
    );

    expect(screen.getByRole("button", { name: "Shared · Work" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Shared · Personal" }));
    expect(screen.getByText("Activity for second")).toBeInTheDocument();
});
