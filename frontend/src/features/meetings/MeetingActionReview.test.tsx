import { fireEvent, render as renderComponent, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactElement, ReactNode } from "react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { MeetingActionReview } from "./MeetingActionReview";
import type { MeetingAction } from "./types";
const execute = vi.hoisted(() => vi.fn().mockResolvedValue({ executed: [], skipped: [], failed: [] }));
const approve = vi.hoisted(() => vi.fn().mockResolvedValue([]));
const update = vi.hoisted(() => vi.fn().mockResolvedValue({}));
const identity = vi.hoisted(() => ({ id: "user-1" }));
vi.mock("@/features/identity/authContext", () => ({ useAuth: () => ({ currentUser: { id: identity.id } }) }));
const decline = vi.hoisted(() => vi.fn().mockResolvedValue([]));
vi.mock("./useMeetingActions", () => ({
    useMeetingActions: () => ({
        approve: { mutateAsync: approve },
        decline: { mutateAsync: decline },
        execute: { mutateAsync: execute },
        update: { mutateAsync: update },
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
function render(element: ReactElement) {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    return renderComponent(element, {
        wrapper: ({ children }: { children: ReactNode }) => (
            <QueryClientProvider client={client}>{children}</QueryClientProvider>
        ),
    });
}
vi.mock("@/features/projects/api", () => ({
    listProjects: vi.fn().mockResolvedValue({ items: [{ id: "project-1", name: "Planning" }], total: 1 }),
}));
describe("meeting action review safety", () => {
    beforeEach(() => {
        execute.mockClear();
        approve.mockClear();
        update.mockClear();
        identity.id = "user-1";
        decline.mockClear();
        window.localStorage.clear();
    });
    it("adds one approved task only after an explicit click", async () => {
        render(<MeetingActionReview meetingId="meeting" actions={[action]} />);
        expect(execute).not.toHaveBeenCalled();
        await userEvent.click(screen.getByRole("button", { name: "Add task" }));
        expect(execute).toHaveBeenCalledWith({
            actionIds: ["action"],
            revisions: { action: 1 },
            idempotencyKey: expect.any(String),
        });
    });
    it("prevents a second execution while the first request is pending", async () => {
        let release: (value: { executed: []; skipped: []; failed: [] }) => void = () => undefined;
        execute.mockImplementationOnce(
            () =>
                new Promise((resolve) => {
                    release = resolve;
                }),
        );
        render(<MeetingActionReview meetingId="meeting" actions={[action]} />);
        const button = screen.getByRole("button", { name: "Add task" });
        fireEvent.click(button);
        fireEvent.click(button);
        expect(execute).toHaveBeenCalledTimes(1);
        release({ executed: [], skipped: [], failed: [] });
    });
    it("reuses the request key after an uncertain action outcome", async () => {
        execute.mockResolvedValueOnce({ executed: [], skipped: [], failed: ["action"] });
        render(<MeetingActionReview meetingId="meeting" actions={[action]} />);
        const button = screen.getByRole("button", { name: "Add task" });
        await userEvent.click(button);
        await userEvent.click(button);
        expect(execute).toHaveBeenCalledTimes(2);
        expect(execute.mock.calls[1]?.[0].idempotencyKey).toBe(execute.mock.calls[0]?.[0].idempotencyKey);
    });
    it("dismisses only the selected proposed task", async () => {
        render(<MeetingActionReview meetingId="meeting" actions={[{ ...action, status: "proposed" }]} />);
        await userEvent.click(screen.getByRole("button", { name: "Dismiss" }));
        expect(decline).toHaveBeenCalledWith({ actionIds: ["action"], revisions: { action: 1 } });
        expect(execute).not.toHaveBeenCalled();
    });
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
        await userEvent.click(screen.getByText("Technical details"));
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
    it.each([{ resolution_status: "needs_review" }, { approved_at: "2000-01-01T00:00:00Z" }])(
        "blocks single and batch execution for ineligible approvals: %j",
        async (patch) => {
            render(<MeetingActionReview meetingId="meeting" actions={[{ ...action, ...patch }]} />);
            await userEvent.click(screen.getByRole("checkbox", { name: /Select Review/ }));
            expect(screen.getByRole("button", { name: "Add task" })).toBeDisabled();
            expect(screen.getByRole("button", { name: "Execute approved" })).toBeDisabled();
            expect(execute).not.toHaveBeenCalled();
        },
    );
    it("keeps previous proposals visible but disabled for a newer transcript", async () => {
        render(
            <MeetingActionReview
                meetingId="meeting"
                transcriptVersion={2}
                actions={[{ ...action, transcript_version: 1 }]}
            />,
        );
        expect(screen.getByText(action.title)).toBeInTheDocument();
        expect(screen.getByRole("button", { name: "Add task" })).toBeDisabled();
        expect(execute).not.toHaveBeenCalled();
    });
    it("displays participant names and links a created task to its project", () => {
        render(
            <MeetingActionReview
                meetingId="meeting"
                actions={[{ ...action, assignee_id: "user", status: "executed", execution_ref: "task-1" }]}
                participants={[
                    {
                        id: "participant",
                        user_id: "user",
                        display_name: "Ada",
                        role: "member",
                        speaker_label: "Speaker 1",
                    },
                ]}
            />,
        );
        expect(screen.getByText("Ada")).toBeInTheDocument();
        expect(screen.getByRole("link", { name: "View project tasks" })).toHaveAttribute("href", "/projects/project-1");
    });
    it("keeps queued outcomes distinct from successful task creation", async () => {
        execute.mockResolvedValueOnce({
            executed: [],
            skipped: [],
            failed: [],
            outcomes: [{ status: "running" }, { status: "requires_review" }],
        });
        render(<MeetingActionReview meetingId="meeting" actions={[action]} />);
        await userEvent.click(screen.getByRole("button", { name: "Add task" }));
        expect(screen.getByRole("status")).toHaveTextContent(
            "0 executed · 0 already executed · 1 in progress · 1 need review",
        );
    });
    it("reviews and approves a task without executing it", async () => {
        render(<MeetingActionReview meetingId="meeting" actions={[{ ...action, status: "proposed" }]} />);
        expect(approve).not.toHaveBeenCalled();
        await userEvent.click(screen.getByRole("button", { name: "Review task" }));
        await userEvent.click(screen.getByRole("button", { name: "Approve task" }));
        expect(approve).toHaveBeenCalledWith({ actionIds: ["action"], revisions: { action: 1 } });
        expect(execute).not.toHaveBeenCalled();
    });
    it("saves a selected project before approval", async () => {
        render(
            <MeetingActionReview
                meetingId="meeting"
                actions={[{ ...action, status: "proposed", parameters_json: {} }]}
            />,
        );
        await userEvent.click(screen.getByRole("button", { name: "Review task" }));
        await screen.findByRole("option", { name: "Planning" });
        await userEvent.selectOptions(screen.getByRole("combobox", { name: "Project" }), "project-1");
        expect(screen.getByRole("button", { name: "Approve task" })).toBeDisabled();
        await userEvent.click(screen.getByRole("button", { name: "Save proposal" }));
        expect(update).toHaveBeenCalledWith(
            expect.objectContaining({
                actionId: "action",
                payload: expect.objectContaining({ project_id: "project-1", expected_revision: 1 }),
            }),
        );
        expect(execute).not.toHaveBeenCalled();
    });
    it.each([false, true])("scopes persisted retries to the actor (switch account: %s)", async (switchAccount) => {
        execute.mockRejectedValueOnce(new Error("connection lost"));
        const view = render(<MeetingActionReview meetingId="meeting" actions={[action]} />);
        await userEvent.click(screen.getByRole("button", { name: "Add task" }));
        const key = execute.mock.calls[0]?.[0].idempotencyKey;
        view.unmount();
        if (switchAccount) identity.id = "user-2";
        render(<MeetingActionReview meetingId="meeting" actions={[action]} />);
        await userEvent.click(screen.getByRole("button", { name: "Add task" }));
        const nextKey = execute.mock.calls[1]?.[0].idempotencyKey;
        if (switchAccount) expect(nextKey).not.toBe(key);
        else expect(nextKey).toBe(key);
    });
});
