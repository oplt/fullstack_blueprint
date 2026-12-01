/**
 * Canonical route contract for the browser application.
 *
 * Keeping path construction in one place prevents navigation links from
 * drifting away from the router and makes deep-link behavior easy to test.
 */
export const ROUTES = {
    home: "/",
    dashboard: "/dashboard",
    calendar: "/calendar",
    meetings: "/meetings",
    meeting: "/meetings/:meetingId",
    projects: "/projects",
    project: "/projects/:projectId",
    ai: "/ai",
    aiModels: "/ai/models",
    aiKnowledge: "/ai/rag",
    aiMemory: "/ai/memory",
    aiAgents: "/ai/agents",
    aiConversations: "/ai/conversations",
    aiUsage: "/ai/usage",
    /** Legacy top-level AI routes redirect into AI Studio. */
    rag: "/rag",
    memory: "/memory",
    agent: "/agent",
    observability: "/admin/observability",
    /** Legacy top-level observability URL; redirects into administration. */
    observabilityLegacy: "/observability",
    profile: "/profile",
    notifications: "/notifications",
    resetPassword: "/reset-password",
    verifyEmail: "/verify-email",
    adminUsers: "/admin/users",
    adminPlatform: "/admin/platform",
    adminSettings: "/admin/settings",
    adminIntegrations: "/admin/integrations",
    appRedirect: "/app",
} as const;

type RoutePath = (typeof ROUTES)[keyof typeof ROUTES];

/** Build a project URL without allowing an id to change the route structure. */
export function projectPath(projectId: string): string {
    const encodedId = encodeURIComponent(projectId.trim());
    return encodedId ? ROUTES.projects + `/${encodedId}` : ROUTES.projects;
}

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
    ROUTES.adminPlatform,
    ROUTES.adminSettings,
    ROUTES.adminIntegrations,
    ROUTES.observability,
] as const;
