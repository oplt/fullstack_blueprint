import { ROUTES } from "@/lib/routePaths";

export { ROUTES, projectPath } from "@/lib/routePaths";

/** Legacy top-level AI routes now live inside AI Studio. */
export const AI_LEGACY_REDIRECTS = [
    { from: ROUTES.rag, to: ROUTES.aiKnowledge },
    { from: ROUTES.memory, to: ROUTES.aiMemory },
    { from: ROUTES.agent, to: ROUTES.aiAgents },
] as const;

export const ADMIN_ROUTES = [
    ROUTES.admin,
    ROUTES.adminUsers,
    ROUTES.adminSettings,
    ROUTES.adminIntegrations,
    ROUTES.observability,
] as const;
