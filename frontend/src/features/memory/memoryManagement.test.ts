import { afterEach, describe, expect, it, vi } from "vitest";
import { correctMemory, downloadMemoryExport, listMemories, reviewMemory, type MemoryItem } from "./api";

const pending: MemoryItem = {
    id: "old-provider-id",
    registry_id: "r1",
    content: "The user likes concise examples.",
    status: "pending_confirmation",
    metadata: {
        user_id: "u",
        agent_id: "a",
        memory_level: "user",
        memory_type: "fact",
        source: "chat",
        version: 3,
    },
};
function respond(body: unknown) {
    const fetch = vi
        .fn()
        .mockResolvedValue(new Response(JSON.stringify(body), { headers: { "Content-Type": "application/json" } }));
    vi.stubGlobal("fetch", fetch);
    return fetch;
}
afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
});

describe("memory management transport", () => {
    it("sends complete list filters", async () => {
        const fetch = respond({ items: [], total: 0 });
        await listMemories({
            memoryLevel: "session",
            runId: "run-1",
            agentId: "a",
            projectId: "p",
            status: "all",
            offset: 240,
        });
        const url = new URL(fetch.mock.calls[0][0], "http://localhost");
        expect(Object.fromEntries(url.searchParams)).toMatchObject({
            run_id: "run-1",
            agent_id: "a",
            project_id: "p",
            memory_level: "session",
            status: "all",
            offset: "240",
        });
    });

    it("confirms by stable registry identity with explicit consent and expected version", async () => {
        const fetch = respond({ ...pending, status: "active" });
        expect((await reviewMemory(pending, "confirm")).status).toBe("active");
        const [path, options] = fetch.mock.calls[0];
        expect(path).toContain("registry%3Ar1/confirm");
        expect(options.headers.get("If-Match")).toBe('"3"');
        expect(JSON.parse(options.body)).toEqual({ consent_status: "explicit" });
    });

    it("rejects a pending response to confirmation instead of claiming success", async () => {
        respond(pending);
        await expect(reviewMemory(pending, "confirm")).rejects.toThrow("did not complete");
    });

    it("does not report a rejected correction as saved", async () => {
        respond({ accepted: false, status: "rejected", rejection_reason: "version_chain_changed" });
        await expect(correctMemory(pending, "new content", "test correction")).rejects.toThrow(
            "This memory changed",
        );
    });
});

describe("memory export completion", () => {
    function exportResponse(body: string) {
        vi.stubGlobal("Blob", NodeBlob);
        vi.stubGlobal(
            "fetch",
            vi.fn().mockResolvedValue(new Response(body, { headers: { "Content-Type": "application/x-ndjson" } })),
        );
        const create = vi.fn().mockReturnValue("blob:memories");
        vi.stubGlobal(
            "URL",
            class extends URL {
                static override createObjectURL = create;
                static override revokeObjectURL = vi.fn();
            },
        );
        vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
        return create;
    }

    it.each(["ok", "partial"] as const)("downloads an export with an explicit %s summary", async (status) => {
        const create = exportResponse(
            JSON.stringify({ kind: "manifest" }) + "\n" + JSON.stringify({ kind: "summary", status }) + "\n",
        );
        expect(await downloadMemoryExport()).toBe(status);
        expect(create).toHaveBeenCalledOnce();
    });

    it.each(['{"kind":"memory"}\n', '{"kind":"summary","status":'])("refuses truncated exports (%s)", async (body) => {
        const create = exportResponse(body);
        await expect(downloadMemoryExport()).rejects.toThrow("Export incomplete");
        expect(create).not.toHaveBeenCalled();
    });
});
import { Blob as NodeBlob } from "node:buffer";
