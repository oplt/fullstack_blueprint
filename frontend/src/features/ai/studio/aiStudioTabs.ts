import { ROUTES } from "@/lib/routePaths";

export type AiStudioTabDefinition = {
    id: string;
    label: string;
    path: string;
};

export const AI_STUDIO_TABS: readonly AiStudioTabDefinition[] = [
    { id: "overview", label: "Overview", path: ROUTES.ai },
    { id: "models", label: "Models", path: ROUTES.aiModels },
    { id: "knowledge", label: "Knowledge & RAG", path: ROUTES.aiKnowledge },
    { id: "memory", label: "Memory", path: ROUTES.aiMemory },
    { id: "agents", label: "Agents", path: ROUTES.aiAgents },
    { id: "conversations", label: "Conversations", path: ROUTES.aiConversations },
    { id: "usage", label: "Usage", path: ROUTES.aiUsage },
];

export function isAiStudioTabActive(pathname: string, tab: AiStudioTabDefinition): boolean {
    if (tab.path === ROUTES.ai) return pathname === ROUTES.ai;
    return pathname === tab.path || pathname.startsWith(`${tab.path}/`);
}

export function useAiStudioTabs(): readonly AiStudioTabDefinition[] {
    return AI_STUDIO_TABS;
}
