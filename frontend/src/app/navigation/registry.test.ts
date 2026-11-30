import { describe, expect, it } from "vitest";

import { NAVIGATION_REGISTRY, navigationByGroup } from "./registry";

describe("navigation registry", () => {
    it("keeps the two-level sidebar groups ordered", () => {
        expect(navigationByGroup("workspace").map((item) => item.id)).toEqual([
            "overview",
            "projects",
            "calendar",
            "ai-studio",
            "integrations",
        ]);
        expect(navigationByGroup("management").map((item) => item.id)).toEqual(["settings", "administration"]);
    });

    it("registers AI Studio sub-pages as a collapsible module group", () => {
        const aiStudio = NAVIGATION_REGISTRY.find((item) => item.id === "ai-studio");
        expect(aiStudio?.children?.map((child) => child.id)).toEqual([
            "ai-playground",
            "ai-knowledge",
            "ai-memory",
            "ai-agents",
        ]);
    });

    it("uses the sidebar label namespace for visible item names", () => {
        const items = NAVIGATION_REGISTRY.flatMap((item) => [item, ...(item.children ?? [])]);

        expect(items.every((item) => item.labelKey.startsWith("sidebar."))).toBe(true);
    });
});
