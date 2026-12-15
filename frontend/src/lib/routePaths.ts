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
    integrations: "/integrations",
    notifications: "/notifications",
    resetPassword: "/reset-password",
    verifyEmail: "/verify-email",
    admin: "/admin",
    adminUsers: "/admin/users",
    adminSettings: "/admin/settings",
    adminIntegrations: "/admin/integrations",
    appRedirect: "/app",
} as const;

/** Build a project URL without allowing an id to change the route structure. */
export function projectPath(projectId: string): string {
    const encodedId = encodeURIComponent(projectId.trim());
    return encodedId ? ROUTES.projects + `/${encodedId}` : ROUTES.projects;
}
