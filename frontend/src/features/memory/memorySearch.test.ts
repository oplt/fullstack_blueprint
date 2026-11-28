import { describe, expect, it } from "vitest";
import { queryKeys } from "../../lib/queryKeys";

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
