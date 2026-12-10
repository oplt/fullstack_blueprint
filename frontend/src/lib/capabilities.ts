import type {
    ApplicationConfiguration,
    CapabilityId,
    CapabilityAvailability,
    CapabilityRoute,
    NavigationEntry,
    ServerCapabilityState,
} from "../app/configuration";

export type CapabilityManifest = {
    id: CapabilityId;
    label: string;
    description: string;
    requiredDependencies: readonly string[];
    optionalDependencies: readonly string[];
    routes: readonly CapabilityRoute[];
    navigation: readonly NavigationEntry[];
    featureFlags: readonly string[];
    requiredPermissions: readonly string[];
    requiredBackendEndpoints: readonly string[];
    serverFeature?: string;
};

type CoreCapabilityOptions = {
    id: CapabilityId;
    label: string;
    path: string;
    icon: NavigationEntry["icon"];
    order: number;
    translationKey: string;
};

function core({ id, label, path, icon, order, translationKey }: CoreCapabilityOptions): CapabilityManifest {
    return {
        id,
        label,
        description: `${label} core capability.`,
        requiredDependencies: ["react", "react-router-dom"],
        optionalDependencies: [],
        routes: [{ path }],
        navigation: [{ id, capability: id, path, label, translationKey, icon, placement: "primary", order }],
        featureFlags: [],
        requiredPermissions: [],
        requiredBackendEndpoints: [],
    };
}

export const CAPABILITY_MANIFESTS: Readonly<Record<CapabilityId, CapabilityManifest>> = {
    dashboard: {
        ...core({
            id: "dashboard",
            label: "Dashboard",
            path: "/dashboard",
            icon: "dashboard",
            order: 10,
            translationKey: "sidebar.overview",
        }),
        featureFlags: ["beta_dashboard"],
    },
    projects: {
        ...core({
            id: "projects",
            label: "Projects",
            path: "/projects",
            icon: "projects",
            order: 20,
            translationKey: "sidebar.projects",
        }),
        serverFeature: "projects",
    },
    profile: {
        ...core({
            id: "profile",
            label: "Profile",
            path: "/profile",
            icon: "profile",
            order: 10,
            translationKey: "sidebar.profile",
        }),
        navigation: [
            {
                id: "profile",
                capability: "profile",
                path: "/profile",
                label: "Profile",
                translationKey: "sidebar.profile",
                icon: "profile",
                placement: "settings",
                order: 10,
            },
        ],
    },
    notifications: {
        ...core({
            id: "notifications",
            label: "Notifications",
            path: "/notifications",
            icon: "notifications",
            order: 30,
            translationKey: "sidebar.notifications",
        }),
        serverFeature: "notifications",
        navigation: [
            {
                id: "notifications",
                capability: "notifications",
                path: "/notifications",
                label: "Notifications",
                translationKey: "sidebar.notifications",
                icon: "notifications",
                placement: "settings",
                order: 20,
            },
        ],
    },
    calendar: {
        ...core({
            id: "calendar",
            label: "Calendar",
            path: "/calendar",
            icon: "calendar",
            order: 30,
            translationKey: "sidebar.calendar",
        }),
        serverFeature: "calendar",
        requiredBackendEndpoints: ["/api/v1/calendar/items"],
    },
    meetings: {
        ...core({
            id: "meetings",
            label: "Meetings",
            path: "/meetings",
            icon: "calendar",
            order: 35,
            translationKey: "sidebar.meetings",
        }),
        serverFeature: "meetings",
        requiredBackendEndpoints: ["/api/v1/meetings"],
    },
    ai: {
        ...core({
            id: "ai",
            label: "AI Studio",
            path: "/ai",
            icon: "ai",
            order: 40,
            translationKey: "sidebar.aiStudio",
        }),
        serverFeature: "ai",
        optionalDependencies: ["recharts"],
        routes: [{ path: "/ai" }, { path: "/ai/models" }, { path: "/ai/conversations" }, { path: "/ai/usage" }],
        requiredBackendEndpoints: ["/api/v1/ai"],
    },
    rag: {
        ...core({
            id: "rag",
            label: "Retrieval",
            path: "/rag",
            icon: "search",
            order: 50,
            translationKey: "sidebar.knowledge",
        }),
        serverFeature: "rag",
        routes: [{ path: "/rag" }, { path: "/ai/rag" }],
        requiredBackendEndpoints: ["/api/v1/rag"],
    },
    memory: {
        ...core({
            id: "memory",
            label: "Memory",
            path: "/memory",
            icon: "memory",
            order: 60,
            translationKey: "sidebar.memory",
        }),
        serverFeature: "memory",
        routes: [{ path: "/memory" }, { path: "/ai/memory" }],
        requiredBackendEndpoints: ["/api/v1/memory"],
    },
    agent: {
        ...core({
            id: "agent",
            label: "Agent",
            path: "/agent",
            icon: "agent",
            order: 70,
            translationKey: "sidebar.agents",
        }),
        serverFeature: "agents",
        routes: [{ path: "/agent" }, { path: "/ai/agents" }],
        requiredBackendEndpoints: ["/api/v1/agent"],
    },
    observability: {
        ...core({
            id: "observability",
            label: "Observability",
            path: "/admin/observability",
            icon: "observability",
            order: 80,
            translationKey: "sidebar.observability",
        }),
        serverFeature: "observability",
        requiredBackendEndpoints: ["/api/v1/observability"],
    },
    admin: {
        ...core({
            id: "admin",
            label: "Administration",
            path: "/admin",
            icon: "admin",
            order: 100,
            translationKey: "sidebar.administration",
        }),
        navigation: [],
        requiredPermissions: ["platform:admin"],
    },
};

export const CAPABILITY_IDS = Object.keys(CAPABILITY_MANIFESTS) as CapabilityId[];

function getCapabilityManifest(capability: CapabilityId): CapabilityManifest {
    return CAPABILITY_MANIFESTS[capability];
}

export function serverStateFromCapabilityAvailability(
    metadata?: { available_features: string[] } | null,
): ServerCapabilityState {
    if (!metadata) return { availableFeatures: [] };
    return { availableFeatures: metadata.available_features };
}

type CapabilityConfiguration = Pick<ApplicationConfiguration, "build" | "deployment">;

function configurationReasons(capability: CapabilityId, configuration: CapabilityConfiguration): string[] {
    const reasons: string[] = [];
    if (!configuration.build.enabledCapabilities.includes(capability)) reasons.push("excluded by build selection");
    if (!configuration.deployment.availableCapabilities.includes(capability)) reasons.push("unavailable in deployment");
    return reasons;
}

function serverFeatureReasons(manifest: CapabilityManifest, server: ServerCapabilityState): string[] {
    if (
        manifest.serverFeature &&
        server.availableFeatures &&
        !server.availableFeatures.includes(manifest.serverFeature)
    ) {
        return [`server feature ${manifest.serverFeature} is disabled`];
    }
    return [];
}

function listRequirementReasons(
    values: readonly string[],
    available: readonly string[] | undefined,
    label: "runtime feature flag" | "permission",
): string[] {
    if (!available) return [];
    return values
        .filter((value) => !available.includes(value))
        .map((value) => `${label} ${value} is ${label === "runtime feature flag" ? "disabled" : "missing"}`);
}

function endpointReasons(manifest: CapabilityManifest, server: ServerCapabilityState): string[] {
    if (!server.backendEndpoints) return [];
    return manifest.requiredBackendEndpoints
        .filter(
            (endpoint) =>
                !server.backendEndpoints?.some(
                    (available) => available === endpoint || available.startsWith(`${endpoint}/`),
                ),
        )
        .map((endpoint) => `backend endpoint ${endpoint} is unavailable`);
}

export function capabilityAvailability(
    capability: CapabilityId,
    configuration: CapabilityConfiguration,
    server: ServerCapabilityState = {},
): CapabilityAvailability {
    const manifest = getCapabilityManifest(capability);
    const reasons = [
        ...configurationReasons(capability, configuration),
        ...serverFeatureReasons(manifest, server),
        ...listRequirementReasons(
            manifest.featureFlags,
            server.featureFlags
                ? Object.keys(server.featureFlags).filter((flag) => server.featureFlags?.[flag])
                : undefined,
            "runtime feature flag",
        ),
        ...listRequirementReasons(manifest.requiredPermissions, server.permissions, "permission"),
        ...endpointReasons(manifest, server),
    ];
    return { capability, available: reasons.length === 0, reasons };
}

export function visibleNavigation(
    navigation: readonly NavigationEntry[],
    configuration: Pick<import("../app/configuration").ApplicationConfiguration, "build" | "deployment">,
    server: ServerCapabilityState = {},
): NavigationEntry[] {
    return navigation
        .filter((entry) => capabilityAvailability(entry.capability, configuration, server).available)
        .sort((left, right) => left.order - right.order);
}
