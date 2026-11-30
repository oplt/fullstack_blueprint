import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import type { ProjectTask } from "@/features/projects/api";
import { TaskListCard } from "./ProjectTaskCards";

const longNotes = "Detailed task context. ".repeat(20);

const task: ProjectTask = {
    id: "task-1",
    project_id: "project-1",
    title: "Review rollout plan",
    description: longNotes,
    status: "todo",
    priority: "high",
    due_date: null,
    position: 0,
    assignee: null,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-02T00:00:00Z",
};

describe("TaskListCard", () => {
    it("keeps long task notes collapsed behind a full-text disclosure", async () => {
        const user = userEvent.setup();
        const { container } = render(<TaskListCard task={task} selected={false} onSelect={vi.fn()} />);

        expect(screen.getByRole("button", { name: "Full task notes" })).toHaveAttribute("aria-expanded", "false");
        const region = container.querySelector('[role="region"]');
        expect(region).not.toBeVisible();

        await user.click(screen.getByRole("button", { name: "Full task notes" }));
        expect(screen.getByRole("button", { name: "Full task notes" })).toHaveAttribute("aria-expanded", "true");
        expect(region).toBeVisible();
    });

    it("does not add a disclosure for short notes", () => {
        render(<TaskListCard task={{ ...task, description: "Short note" }} selected={false} onSelect={vi.fn()} />);

        expect(screen.queryByRole("button", { name: "Full task notes" })).not.toBeInTheDocument();
        expect(screen.getByText("Short note")).toBeInTheDocument();
    });
});
