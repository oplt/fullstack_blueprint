import { describe, expect, it } from "vitest";
import { createApplicationConfiguration } from "@/app/configuration";
import type { CapabilityAvailability } from "@/features/capabilities/api";
import { ROUTES } from "@/lib/routePaths";
import { AI_STUDIO_TABS, getVisibleAiStudioTabs, isAiStudioTabActive } from "./aiStudioTabs";

function metadata(features: string[]): CapabilityAvailability {
    return {
        available_features: features,
        speech: { enabled: features.includes("speech"), max_duration_seconds: 60, max_audio_bytes: 5_242_880 },
    };
}

const ids = (tabs: ReturnType<typeof getVisibleAiStudioTabs>) => tabs.map((tab) => tab.id);

describe("AI Studio tabs", () => {
    it("shows only tabs whose capability and feature are available", () => {
        const tabs = getVisibleAiStudioTabs(createApplicationConfiguration(), metadata(["ai", "agents"]));
        expect(ids(tabs)).toEqual(["overview", "models", "agents", "conversations", "usage"]);
    });

    it("reveals RAG and memory when their features are enabled", () => {
        const tabs = getVisibleAiStudioTabs(
            createApplicationConfiguration(),
            metadata(["ai", "agents", "rag", "memory", "mcp"]),
        );
        expect(ids(tabs)).toEqual(["overview", "models", "knowledge", "memory", "agents", "conversations", "usage"]);
    });

    it("respects deployment capability restrictions", () => {
        const configuration = createApplicationConfiguration({
            deployment: {
                availableCapabilities: ["ai", "profile", "admin"],
                environment: "test",
                source: "deployment",
            },
        });
        expect(ids(getVisibleAiStudioTabs(configuration, metadata(["ai"])))).toEqual([
            "overview",
            "models",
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
