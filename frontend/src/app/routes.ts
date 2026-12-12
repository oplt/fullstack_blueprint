import { ROUTES } from "@/lib/routePaths";

export { ROUTES, projectPath } from "@/lib/routePaths";

type RoutePath = (typeof ROUTES)[keyof typeof ROUTES];

export type FeatureRoute = {
    path: RoutePath;
    feature: string;
};

export const FEATURE_ROUTES = [
    { path: ROUTES.calendar, feature: "calendar" },
    { path: ROUTES.meetings, feature: "meetings" },
    { path: ROUTES.ai, feature: "ai" },
    { path: ROUTES.aiKnowledge, feature: "rag" },
    { path: ROUTES.aiMemory, feature: "memory" },
    { path: ROUTES.aiAgents, feature: "agents" },
    { path: ROUTES.observability, feature: "observability" },
] as const satisfies readonly FeatureRoute[];

/** Legacy top-level AI routes now live inside AI Studio. */
export const AI_LEGACY_REDIRECTS = [
    { from: ROUTES.rag, to: ROUTES.aiKnowledge },
    { from: ROUTES.memory, to: ROUTES.aiMemory },
    { from: ROUTES.agent, to: ROUTES.aiAgents },
] as const;

export const ADMIN_ROUTES = [
    ROUTES.adminUsers,
    ROUTES.adminSettings,
    ROUTES.adminIntegrations,
    ROUTES.observability,
] as const;
