import { describe, expect, it } from "vitest";
import { QueryClient } from "@tanstack/react-query";

import { clearUserSessionCache, queryKeys, resetUserSessionCache } from "./queryKeys";
describe("user session query isolation", () => {
    it("clears user-scoped records before a new identity is published", async () => {
        const client = new QueryClient();
        client.setQueryData(queryKeys.projects.all, [{ id: "old-user-project" }]);
        client.setQueryData(queryKeys.users.profile, { user_id: "old-user" });

        await clearUserSessionCache(client);

        expect(client.getQueryData(queryKeys.projects.all)).toBeUndefined();
        expect(client.getQueryData(queryKeys.users.profile)).toBeUndefined();
        client.clear();
    });

    it.each([
        ["logout", clearUserSessionCache],
        ["sign-in", resetUserSessionCache],
    ] as const)("preserves only the public metadata query on %s", async (_transition, reset) => {
        const client = new QueryClient();
        const metadata = { app_name: "Fullstack Blueprint" };
        const scopedMetadataKey = [...queryKeys.platform.metadata, "user-1"];
        client.setQueryData(queryKeys.platform.metadata, metadata);
        client.setQueryData(scopedMetadataKey, { permissions: ["private"] });
        client.setQueryData(queryKeys.projects.all, [{ id: "private-project" }]);
        client.setQueryData(queryKeys.platform.subscription, { plan: "private-plan" });
        client.getMutationCache().build(client, { mutationKey: ["private-mutation"] });

        await reset(client);

        expect(client.getQueryData(queryKeys.platform.metadata)).toEqual(metadata);
        expect(client.getQueryData(scopedMetadataKey)).toBeUndefined();
        expect(client.getQueryData(queryKeys.projects.all)).toBeUndefined();
        expect(client.getQueryData(queryKeys.platform.subscription)).toBeUndefined();
        expect(client.getMutationCache().getAll()).toHaveLength(0);
        client.clear();
    });
});

describe("rag query keys", () => {
    it("distinguishes document pages by limit and offset", () => {
        const twenty = queryKeys.rag.documents({ projectId: "p1", limit: 20, offset: 0 });
        const fifty = queryKeys.rag.documents({ projectId: "p1", limit: 50, offset: 0 });
        const nextPage = queryKeys.rag.documents({ projectId: "p1", limit: 20, offset: 20 });
        expect(twenty).not.toEqual(fifty);
        expect(twenty).not.toEqual(nextPage);
        expect(queryKeys.rag.documents({ projectId: "p1", limit: 20, offset: 0 })).toEqual(twenty);
    });

    it("distinguishes chunk pages by content mode", () => {
        const snippet = queryKeys.rag.chunks({ documentId: "d1", limit: 20, offset: 0, contentMode: "snippet" });
        const full = queryKeys.rag.chunks({ documentId: "d1", limit: 20, offset: 0, contentMode: "full" });
        expect(snippet).not.toEqual(full);
    });

    it("provides prefix keys for invalidating all pages", () => {
        expect(queryKeys.rag.documents({ projectId: "p1", limit: 20, offset: 0 })[0]).toBe(
            queryKeys.rag.documentsAll[0],
        );
        expect(queryKeys.rag.documentsAll).toEqual(["rag", "documents"]);
        expect(queryKeys.rag.chunksAll).toEqual(["rag", "chunks"]);
        expect(queryKeys.rag.queriesAll).toEqual(["rag", "queries"]);
    });
});
