import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { MeetingActionReview } from "./MeetingActionReview";
import type { MeetingAction } from "./types";
const execute = vi.hoisted(() => vi.fn().mockResolvedValue({ executed: [], skipped: [], failed: [] }));
vi.mock("./useMeetingActions", () => ({
    useMeetingActions: () => ({
        approve: { mutateAsync: vi.fn() },
        decline: { mutateAsync: vi.fn() },
        execute: { mutateAsync: execute },
        update: { mutateAsync: vi.fn() },
    }),
}));
const action: MeetingAction = {
    id: "action",
    action_type: "task.create",
    title: "Review requirements",
    priority: "medium",
    status: "approved",
    requires_approval: true,
    analysis_version: 1,
    revision: 1,
    resolution_status: "resolved",
    parameters_json: { project_id: "project-1" },
    parameters_hash: "hash-1",
    evidence_json: [],
};
describe("meeting action review safety", () => {
    it("executes selected approved revisions with a request key", async () => {
        render(<MeetingActionReview meetingId="meeting" actions={[action]} />);
        await userEvent.click(screen.getByRole("checkbox", { name: /Select Review/ }));
        await userEvent.click(screen.getByRole("button", { name: /Execute approved/ }));
        expect(execute).toHaveBeenCalledWith({
            actionIds: ["action"],
            revisions: { action: 1 },
            idempotencyKey: expect.any(String),
        });
    });
    it("invalidates selections when a proposal revision changes", async () => {
        const view = render(<MeetingActionReview meetingId="meeting" actions={[action]} />);
        await userEvent.click(screen.getByRole("checkbox", { name: /Select Review/ }));
        view.rerender(
            <MeetingActionReview meetingId="meeting" actions={[{ ...action, revision: 2, status: "proposed" }]} />,
        );
        expect(screen.getByRole("checkbox", { name: /Select Review/ })).not.toBeChecked();
    });
    it("shows parameters and invalidates selections when their hash changes", async () => {
        const view = render(<MeetingActionReview meetingId="meeting" actions={[action]} />);
        expect(screen.getByText("project-1")).toBeInTheDocument();
        await userEvent.click(screen.getByRole("checkbox", { name: /Select Review/ }));
        view.rerender(<MeetingActionReview meetingId="meeting" actions={[{ ...action, parameters_hash: "hash-2" }]} />);
        expect(screen.getByRole("checkbox", { name: /Select Review/ })).not.toBeChecked();
    });
    it("allows an unresolved proposal to be selected for decline but not approval", () => {
        render(
            <MeetingActionReview
                meetingId="meeting"
                actions={[{ ...action, status: "proposed", resolution_status: "needs_review" }]}
            />,
        );
        expect(screen.getByRole("checkbox", { name: /Select Review/ })).toBeInTheDocument();
        expect(screen.getByRole("button", { name: /Approve selected/ })).toBeDisabled();
        expect(screen.getByRole("button", { name: /Edit/ })).toBeEnabled();
    });
});
