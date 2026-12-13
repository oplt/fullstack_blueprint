import { useMemo } from "react";
import { useTranslation } from "react-i18next";
import { Activity, Plug, Settings, UserRound, Users } from "lucide-react";
import type { LucideIcon } from "lucide-react";

import { useAuth } from "@/features/identity/useAuth";

import { ROUTES } from "../routes";

export type SectionId = "settings" | "administration";

export type SectionTabDefinition = {
    id: string;
    labelKey: string;
    path: string;
    search?: string;
    icon: LucideIcon;
    adminOnly?: boolean;
    order: number;
};

export type SectionTab = Omit<SectionTabDefinition, "labelKey" | "adminOnly" | "order"> & {
    label: string;
};

const SECTION_TABS: Record<SectionId, readonly SectionTabDefinition[]> = {
    settings: [
        {
            id: "profile",
            labelKey: "sidebar.profile",
            path: ROUTES.profile,
            icon: UserRound,
            order: 10,
        },
        {
            id: "notifications",
            labelKey: "sidebar.notifications",
            path: ROUTES.profile,
            search: "?tab=notifications",
            icon: UserRound,
            order: 20,
        },
    ],
    administration: [
        {
            id: "users",
            labelKey: "sidebar.users",
            path: ROUTES.adminUsers,
            icon: Users,
            adminOnly: true,
            order: 10,
        },
        {
            id: "settings",
            labelKey: "sidebar.adminSettings",
            path: ROUTES.adminSettings,
            icon: Settings,
            adminOnly: true,
            order: 15,
        },
        {
            id: "integrations",
            labelKey: "sidebar.integrations",
            path: ROUTES.adminIntegrations,
            icon: Plug,
            adminOnly: true,
            order: 20,
        },
        {
            id: "observability",
            labelKey: "sidebar.observability",
            path: ROUTES.observability,
            icon: Activity,
            adminOnly: true,
            order: 30,
        },
    ],
};

export function getVisibleSectionTabs(section: SectionId, isAdmin: boolean): SectionTabDefinition[] {
    return SECTION_TABS[section].filter((tab) => !tab.adminOnly || isAdmin);
}

export function useSectionTabs(section: SectionId): SectionTab[] {
    const { isAdmin } = useAuth();
    const { t } = useTranslation();

    return useMemo(
        () =>
            getVisibleSectionTabs(section, isAdmin).map((tab) => ({
                id: tab.id,
                path: tab.path,
                search: tab.search,
                icon: tab.icon,
                label: t(tab.labelKey),
            })),
        [isAdmin, section, t],
    );
}

export function getActiveSectionTab(
    pathname: string,
    tabs: readonly SectionTab[],
    search = "",
): SectionTab | undefined {
    const searchTab = tabs.find((tab) => tab.search && tab.search === search && pathname === tab.path);
    if (searchTab) return searchTab;
    return [...tabs]
        .sort((left, right) => right.path.length - left.path.length)
        .find((tab) => !tab.search && (pathname === tab.path || pathname.startsWith(`${tab.path}/`)));
}
