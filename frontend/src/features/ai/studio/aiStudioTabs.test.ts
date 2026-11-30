import { describe, expect, it } from "vitest";
import { createApplicationConfiguration } from "@/app/configuration";
import type { PlatformMetadata } from "@/features/platform/api";
import { ROUTES } from "@/app/routes";
import { AI_STUDIO_TABS, getVisibleAiStudioTabs, isAiStudioTabActive } from "./aiStudioTabs";

function metadata(features: string[]): PlatformMetadata {
    return {
        available_features: features,
        app_name: "Test",
        core_domain_singular: "project",
        core_domain_plural: "projects",
        module_pack: "full_platform",
        enabled_modules: ["ai"],
        module_catalog: [{ key: "ai", label: "AI", description: "", user_visible: true, enabled: true }],
        available_module_packs: [],
        mfa_enabled: false,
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
