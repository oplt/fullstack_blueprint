import { useMemo } from "react";
import { useCapabilityAvailability } from "@/features/capabilities/hooks";
import { useApplicationConfiguration } from "@/app/configuration";
import type { ApplicationConfiguration, CapabilityId } from "@/app/configuration";
import { ROUTES } from "@/lib/routePaths";
import type { CapabilityAvailability } from "@/features/capabilities/api";
import { capabilityAvailability, serverStateFromCapabilityAvailability } from "@/lib/capabilities";

export type AiStudioTabDefinition = {
    id: string;
    label: string;
    path: string;
    capability: CapabilityId;
    /** Optional server capability that must also be enabled. */
    feature?: string;
};

/** Single source of truth for AI Studio route-aware navigation. */
export const AI_STUDIO_TABS: readonly AiStudioTabDefinition[] = [
    { id: "overview", label: "Overview", path: ROUTES.ai, capability: "ai" },
    { id: "models", label: "Models", path: ROUTES.aiModels, capability: "ai" },
    {
        id: "knowledge",
        label: "Knowledge & RAG",
        path: ROUTES.aiKnowledge,
        capability: "rag",
        feature: "rag",
    },
    { id: "memory", label: "Memory", path: ROUTES.aiMemory, capability: "memory", feature: "memory" },
    { id: "agents", label: "Agents", path: ROUTES.aiAgents, capability: "agent", feature: "agents" },
    { id: "conversations", label: "Conversations", path: ROUTES.aiConversations, capability: "ai" },
    { id: "usage", label: "Usage", path: ROUTES.aiUsage, capability: "ai" },
];

export function isAiStudioTabActive(pathname: string, tab: AiStudioTabDefinition): boolean {
    if (tab.path === ROUTES.ai) return pathname === ROUTES.ai;
    return pathname === tab.path || pathname.startsWith(`${tab.path}/`);
}

export function getVisibleAiStudioTabs(
    configuration: ApplicationConfiguration,
    metadata?: CapabilityAvailability | null,
): AiStudioTabDefinition[] {
    const server = serverStateFromCapabilityAvailability(metadata);
    const features = metadata?.available_features ?? [];
    return AI_STUDIO_TABS.filter((tab) => {
        if (!capabilityAvailability(tab.capability, configuration, server).available) return false;
        if (tab.feature && !features.includes(tab.feature)) return false;
        return true;
    });
}

export function useAiStudioTabs(): AiStudioTabDefinition[] {
    const configuration = useApplicationConfiguration();
    const { data: metadata } = useCapabilityAvailability();
    return useMemo(() => getVisibleAiStudioTabs(configuration, metadata), [configuration, metadata]);
}
