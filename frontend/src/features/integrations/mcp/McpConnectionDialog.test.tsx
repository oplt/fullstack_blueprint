import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { McpConnectionDialog } from "./McpConnectionDialog";
import { connect, rotateCredentials } from "./api";

vi.mock("./api", async () => {
    const actual = await vi.importActual<typeof import("./api")>("./api");
    return { ...actual, connect: vi.fn(), rotateCredentials: vi.fn() };
});

const server = {
    name: "trusted-tools",
    display_name: "Trusted tools",
    description: "Read-only research tools.",
    host: "tools.example.test",
    auth: "bearer" as const,
    capabilities: ["search"],
};

describe("McpConnectionDialog", () => {
    beforeEach(() => {
        vi.mocked(connect).mockResolvedValue({} as never);
        vi.mocked(rotateCredentials).mockResolvedValue({} as never);
    });

    it("collects a credential without rendering an inline connection form", async () => {
        const user = userEvent.setup();
        const onOpenChange = vi.fn();
        const onCompleted = vi.fn();
        const created = { id: "new-account" } as Awaited<ReturnType<typeof connect>>;
        vi.mocked(connect).mockResolvedValue(created);
        render(
            <McpConnectionDialog server={server} open={true} onOpenChange={onOpenChange} onCompleted={onCompleted} />,
        );

        expect(screen.getByRole("dialog")).toBeInTheDocument();
        expect(screen.getByLabelText("Bearer token")).toHaveAttribute("type", "password");
        await user.type(screen.getByLabelText("Account label (optional)"), " Work ");
        await user.type(screen.getByLabelText("Bearer token"), "token-value");
        await user.click(screen.getByRole("button", { name: "Verify and connect" }));

        expect(connect).toHaveBeenCalledWith("trusted-tools", "token-value", "Work");
        expect(onCompleted).toHaveBeenCalledExactlyOnceWith(created);
        expect(onOpenChange).toHaveBeenCalledWith(false);
    });

    it("does not ask for a secret for a no-auth server", () => {
        render(
            <McpConnectionDialog
                server={{ ...server, auth: "none" }}
                open={true}
                onOpenChange={vi.fn()}
                onCompleted={vi.fn()}
            />,
        );
        expect(screen.queryByLabelText("Bearer token")).not.toBeInTheDocument();
        expect(screen.getByText(/does not require a credential/i)).toBeInTheDocument();
    });
});
