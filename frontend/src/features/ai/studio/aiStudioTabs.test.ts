import { describe, expect, it } from "vitest";
import { ROUTES } from "@/lib/routePaths";
import { AI_STUDIO_TABS, isAiStudioTabActive } from "./aiStudioTabs";

describe("AI Studio tabs", () => {
    it("shows every AI Studio tab", () => {
        expect(AI_STUDIO_TABS.map((tab) => tab.id)).toEqual([
            "overview",
            "models",
            "knowledge",
            "memory",
            "agents",
            "conversations",
            "usage",
        ]);
    });

    it("marks nested AI routes active without leaking into siblings", () => {
        const knowledge = AI_STUDIO_TABS.find((tab) => tab.id === "knowledge")!;
        const overview = AI_STUDIO_TABS.find((tab) => tab.id === "overview")!;
        expect(isAiStudioTabActive(ROUTES.aiKnowledge, knowledge)).toBe(true);
        expect(isAiStudioTabActive(`${ROUTES.aiKnowledge}/documents`, knowledge)).toBe(true);
        expect(isAiStudioTabActive(ROUTES.aiModels, knowledge)).toBe(false);
        expect(isAiStudioTabActive(ROUTES.ai, overview)).toBe(true);
        expect(isAiStudioTabActive(ROUTES.aiModels, overview)).toBe(false);
    });
});
