import { describe, expect, it, vi } from "vitest";
import { moveProjectTask, type ProjectTask } from "./api";
import { moveTaskInList } from "./projectTaskModel";

function task(id: string, status: ProjectTask["status"], position: number): ProjectTask {
    return {
        id,
        project_id: "p1",
        title: `Task ${id}`,
        description: null,
        status,
        priority: "medium",
        due_date: null,
        position,
        assignee: null,
        created_at: `2024-01-01T00:00:0${position}Z`,
        updated_at: `2024-01-01T00:00:0${position}Z`,
    };
}

describe("moveTaskInList", () => {
    it("moves a task to the end of a target column", () => {
        const tasks = [task("a", "todo", 0), task("b", "todo", 1), task("c", "done", 0)];
        const next = moveTaskInList(tasks, "b", "done", null);
        expect(next.map((t) => `${t.id}:${t.status}`)).toEqual(["a:todo", "c:done", "b:done"]);
    });

    it("inserts before an anchor task", () => {
        const tasks = [task("a", "todo", 0), task("b", "todo", 1), task("c", "todo", 2)];
        const next = moveTaskInList(tasks, "c", "todo", "a");
        expect(next.map((t) => t.id)).toEqual(["c", "a", "b"]);
    });

    it("ignores an unknown task id", () => {
        const tasks = [task("a", "todo", 0)];
        expect(moveTaskInList(tasks, "missing", "done", null)).toEqual(tasks);
    });
});

describe("moveProjectTask", () => {
    it("sends the server-side move payload", async () => {
        const fetchMock = vi.fn(
            async () => new Response(JSON.stringify([]), { headers: { "Content-Type": "application/json" } }),
        );
        vi.stubGlobal("fetch", fetchMock);
        try {
            await moveProjectTask("p1", { task_id: "t1", status: "review", before_task_id: "t2" });
            const [, init] = fetchMock.mock.calls[0] as unknown as [unknown, RequestInit | undefined];
            expect(String(init?.method)).toBe("PUT");
            expect(JSON.parse(String(init?.body))).toEqual({ task_id: "t1", status: "review", before_task_id: "t2" });
        } finally {
            vi.unstubAllGlobals();
        }
    });
});
