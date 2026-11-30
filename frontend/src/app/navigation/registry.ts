import { Bot, FolderKanban, LayoutDashboard, Plug, Settings, ShieldCheck } from "lucide-react";

import { ROUTES } from "../routes";
import type { NavigationGroupId, NavigationItem } from "./types";

/**
 * Module navigation registry.
 *
 * Feature modules register their navigation metadata here instead of the
 * sidebar hardcoding a list of application features. Visibility is resolved at
 * runtime by `useNavigation` using capabilities, roles and platform metadata.
 */
export const NAVIGATION_REGISTRY: readonly NavigationItem[] = [
    {
        id: "overview",
        labelKey: "sidebar.overview",
        path: ROUTES.dashboard,
        icon: LayoutDashboard,
        group: "workspace",
        capability: "dashboard",
        order: 10,
    },
    {
        id: "projects",
        labelKey: "sidebar.projects",
        path: ROUTES.projects,
        icon: FolderKanban,
        group: "workspace",
        capability: "projects",
        order: 20,
    },
    {
        id: "ai-studio",
        labelKey: "sidebar.aiStudio",
        path: ROUTES.ai,
        icon: Bot,
        group: "workspace",
        capability: "ai",
        matchPrefixes: [ROUTES.ai],
        order: 40,
    },
    {
        id: "integrations",
        labelKey: "sidebar.integrations",
        path: ROUTES.integrations,
        icon: Plug,
        group: "workspace",
        capability: "platform",
        featureAny: ["messaging", "mcp"],
        order: 50,
    },
    {
        id: "settings",
        labelKey: "sidebar.settings",
        path: ROUTES.profile,
        icon: Settings,
        group: "management",
        capability: "profile",
        matchPrefixes: [ROUTES.profile, ROUTES.notifications],
        order: 10,
    },
    {
        id: "administration",
        labelKey: "sidebar.administration",
        path: ROUTES.adminUsers,
        icon: ShieldCheck,
        group: "management",
        capability: "admin",
        adminOnly: true,
        matchPrefixes: ["/admin", ROUTES.observability],
        order: 20,
    },
];

export function navigationByGroup(group: NavigationGroupId): NavigationItem[] {
    return NAVIGATION_REGISTRY.filter((item) => item.group === group).sort((left, right) => left.order - right.order);
}
