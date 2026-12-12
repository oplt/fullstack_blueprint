export type CapabilityId =
    | "dashboard"
    | "projects"
    | "calendar"
    | "meetings"
    | "ai"
    | "rag"
    | "memory"
    | "agent"
    | "observability"
    | "profile"
    | "notifications"
    | "admin";

export type NavigationPlacement = "primary" | "settings";
export type NavigationIcon =
    | "dashboard"
    | "projects"
    | "calendar"
    | "ai"
    | "search"
    | "memory"
    | "agent"
    | "observability"
    | "profile"
    | "notifications"
    | "admin";

export type NavigationEntry = {
    id: string;
    capability: CapabilityId;
    path: string;
    label: string;
    translationKey?: string;
    icon: NavigationIcon;
    placement: NavigationPlacement;
    order: number;
    adminOnly?: boolean;
};

export type CapabilityRoute = {
    path: string;
    feature?: string;
    adminOnly?: boolean;
};

export type ServerCapabilityState = {
    availableFeatures?: readonly string[];
    featureFlags?: Readonly<Record<string, boolean>>;
    permissions?: readonly string[];
    backendEndpoints?: readonly string[];
};

export type CapabilityAvailability = {
    capability: CapabilityId;
    available: boolean;
    reasons: readonly string[];
};
