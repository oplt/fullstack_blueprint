import { describe, expect, it } from "vitest";
import { reconcileConfigDraft, reconcileRecordDrafts } from "./platformAdminModel";
import { reconcileConfigDrafts } from "./settingsModel";

describe("admin draft reconciliation", () => {
    it("preserves edited records when server data changes", () => {
        const oldServer = { a: { name: "A", price_cents: "100" }, b: { name: "B", price_cents: "200" } };
        const current = { a: { name: "A edited", price_cents: "100" }, b: { name: "B", price_cents: "200" } };
        const newServer = { a: { name: "A", price_cents: "150" }, b: { name: "B", price_cents: "300" } };
        const next = reconcileRecordDrafts(current, oldServer, newServer);
        expect(next.a.name).toBe("A edited");
        expect(next.b.price_cents).toBe("300");
    });

    it("replaces untouched config when unchanged", () => {
        const oldServer = { app_name: "Old", module_pack: "lean_saas" };
        const newServer = { app_name: "New", module_pack: "lean_saas" };
        expect(reconcileConfigDraft(oldServer, oldServer, newServer)).toEqual(newServer);
    });

    it("preserves edited config values", () => {
        const oldServer = { app_name: "Old" };
        const current = { app_name: "Edited" };
        expect(reconcileConfigDraft(current, oldServer, { app_name: "New" })).toEqual(current);
    });

    it("reconciles flat config drafts key by key", () => {
        const oldServer = { APP_NAME: "old", SECRET: "x" };
        const current = { APP_NAME: "edited", SECRET: "x" };
        const newServer = { APP_NAME: "new", SECRET: "y" };
        expect(reconcileConfigDrafts(current, oldServer, newServer)).toEqual({ APP_NAME: "edited", SECRET: "y" });
    });
});
