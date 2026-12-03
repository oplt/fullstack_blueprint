import { afterEach, describe, expect, it, vi } from "vitest";
import { queryKeys } from "../../lib/queryKeys";
import { searchMemories } from "./api";

afterEach(() => vi.unstubAllGlobals());

describe("memory search availability", () => {
    it("keeps partial status even when a channel returns no hits", async () => {
        vi.stubGlobal(
            "fetch",
            vi.fn().mockResolvedValue(
                new Response("[]", {
                    headers: { "Content-Type": "application/json", "X-Memory-Search-Status": "partial" },
                }),
            ),
        );
        expect(await searchMemories({ query: "ID-9472" })).toEqual({ items: [], status: "partial" });
    });

    it("surfaces provider unavailability as an API error", async () => {
        vi.stubGlobal(
            "fetch",
            vi
                .fn()
                .mockResolvedValue(
                    new Response(JSON.stringify({ detail: "Memory search unavailable" }), {
                        status: 503,
                        headers: { "Content-Type": "application/json" },
                    }),
                ),
        );
        await expect(searchMemories({ query: "ID-9472" })).rejects.toMatchObject({ status: 503 });
    });
});

describe("memory search query keys", () => {
    it("distinguishes searches by submitted criteria", () => {
        const a = queryKeys.memory.search("policy", { agentId: "default", projectId: "p1" });
        const b = queryKeys.memory.search("policy", { agentId: "default", projectId: "p2" });
        const c = queryKeys.memory.search("billing", { agentId: "default", projectId: "p1" });
        expect(a).not.toEqual(b);
        expect(a).not.toEqual(c);
        expect(queryKeys.memory.search("policy", { agentId: "default", projectId: "p1" })).toEqual(a);
    });

    it("keeps a stable prefix for invalidating all searches", () => {
        expect(queryKeys.memory.search("q", {}).slice(0, 2)).toEqual(["memory", "search"]);
    });
});
