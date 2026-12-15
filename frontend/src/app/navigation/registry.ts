import { AudioLines, Bot, FolderKanban, LayoutDashboard, ShieldCheck } from "lucide-react";

import { ROUTES } from "../routes";
import type { NavigationGroupId, NavigationItem } from "./types";

/**
 * Module navigation registry.
 *
 * Feature modules register their navigation metadata here instead of the
 * sidebar hardcoding a list of application features. Visibility is resolved at
 * runtime by `useNavigation` using the user role.
 */
export const NAVIGATION_REGISTRY: readonly NavigationItem[] = [
    {
        id: "overview",
        labelKey: "sidebar.overview",
        path: ROUTES.dashboard,
        icon: LayoutDashboard,
        group: "workspace",
        order: 10,
    },
    {
        id: "projects",
        labelKey: "sidebar.projects",
        path: ROUTES.projects,
        icon: FolderKanban,
        group: "workspace",
        order: 20,
    },
    {
        id: "meetings",
        labelKey: "sidebar.meetings",
        path: ROUTES.meetings,
        icon: AudioLines,
        group: "workspace",
        matchPrefixes: [ROUTES.meetings],
        order: 30,
    },
    {
        id: "ai-studio",
        labelKey: "sidebar.aiStudio",
        path: ROUTES.ai,
        icon: Bot,
        group: "workspace",
        matchPrefixes: [ROUTES.ai],
        order: 40,
    },
    {
        id: "administration",
        labelKey: "sidebar.administration",
        path: ROUTES.admin,
        icon: ShieldCheck,
        group: "management",
        adminOnly: true,
        matchPrefixes: ["/admin"],
        order: 20,
    },
];

export function navigationByGroup(group: NavigationGroupId): NavigationItem[] {
    return NAVIGATION_REGISTRY.filter((item) => item.group === group).sort((left, right) => left.order - right.order);
}
