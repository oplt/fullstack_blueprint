import { describe, expect, it } from "vitest";

import { NAVIGATION_REGISTRY, navigationByGroup } from "./registry";

describe("navigation registry", () => {
    it("keeps the two-level sidebar groups ordered", () => {
        expect(navigationByGroup("workspace").map((item) => item.id)).toEqual([
            "overview",
            "projects",
            "meetings",
            "ai-studio",
        ]);
        expect(navigationByGroup("management").map((item) => item.id)).toEqual([
            "settings",
            "integrations",
            "administration",
        ]);
    });

    it("keeps AI Studio as one navigation item with nested-route matching", () => {
        const aiStudio = NAVIGATION_REGISTRY.find((item) => item.id === "ai-studio");
        expect(aiStudio?.children).toBeUndefined();
        expect(aiStudio?.path).toBe("/ai");
        expect(aiStudio?.matchPrefixes).toEqual(["/ai"]);
    });

    it("uses the sidebar label namespace for visible item names", () => {
        const items = NAVIGATION_REGISTRY.flatMap((item) => [item, ...(item.children ?? [])]);

        expect(items.every((item) => item.labelKey.startsWith("sidebar."))).toBe(true);
    });
});
