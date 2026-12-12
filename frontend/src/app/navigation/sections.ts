import { useMemo } from "react";
import { useTranslation } from "react-i18next";
import { Activity, Plug, Settings, UserRound, Users } from "lucide-react";
import type { LucideIcon } from "lucide-react";

import { useAuth } from "@/features/identity/useAuth";
import { useCapabilityAvailability } from "@/features/capabilities/hooks";
import { capabilityAvailability, serverStateFromCapabilityAvailability } from "@/lib/capabilities";

import { useApplicationConfiguration } from "../configuration";
import type { ApplicationConfiguration, CapabilityId, ServerCapabilityState } from "../configuration";
import { ROUTES } from "../routes";

export type SectionId = "settings" | "administration";

export type SectionTabDefinition = {
    id: string;
    labelKey: string;
    path: string;
    search?: string;
    icon: LucideIcon;
    capability?: CapabilityId;
    serverFeature?: string;
    adminOnly?: boolean;
    order: number;
};

export type SectionTab = Omit<SectionTabDefinition, "labelKey" | "capability" | "adminOnly" | "order"> & {
    label: string;
};

const SECTION_TABS: Record<SectionId, readonly SectionTabDefinition[]> = {
    settings: [
        {
            id: "profile",
            labelKey: "sidebar.profile",
            path: ROUTES.profile,
            icon: UserRound,
            capability: "profile",
            order: 10,
        },
        {
            id: "notifications",
            labelKey: "sidebar.notifications",
            path: ROUTES.profile,
            search: "?tab=notifications",
            icon: UserRound,
            capability: "notifications",
            order: 20,
        },
    ],
    administration: [
        {
            id: "users",
            labelKey: "sidebar.users",
            path: ROUTES.adminUsers,
            icon: Users,
            capability: "admin",
            serverFeature: "admin_api",
            adminOnly: true,
            order: 10,
        },
        {
            id: "settings",
            labelKey: "sidebar.adminSettings",
            path: ROUTES.adminSettings,
            icon: Settings,
            capability: "admin",
            serverFeature: "settings_api",
            adminOnly: true,
            order: 15,
        },
        {
            id: "integrations",
            labelKey: "sidebar.integrations",
            path: ROUTES.adminIntegrations,
            icon: Plug,
            capability: "admin",
            serverFeature: "integrations",
            adminOnly: true,
            order: 20,
        },
        {
            id: "observability",
            labelKey: "sidebar.observability",
            path: ROUTES.observability,
            icon: Activity,
            capability: "observability",
            adminOnly: true,
            order: 30,
        },
    ],
};

type SectionAvailabilityContext = {
    isAdmin: boolean;
    configuration: ApplicationConfiguration;
    server: ServerCapabilityState;
};

export function getVisibleSectionTabs(section: SectionId, context: SectionAvailabilityContext): SectionTabDefinition[] {
    return SECTION_TABS[section].filter((tab) => {
        if (tab.adminOnly && !context.isAdmin) return false;
        if (tab.serverFeature && !context.server.availableFeatures?.includes(tab.serverFeature)) return false;
        if (!tab.capability) return true;
        return capabilityAvailability(tab.capability, context.configuration, context.server).available;
    });
}

export function useSectionTabs(section: SectionId): SectionTab[] {
    const { isAdmin } = useAuth();
    const { t } = useTranslation();
    const configuration = useApplicationConfiguration();
    const { data: metadata } = useCapabilityAvailability();

    return useMemo(
        () =>
            getVisibleSectionTabs(section, {
                isAdmin,
                configuration,
                server: serverStateFromCapabilityAvailability(metadata),
            }).map((tab) => ({
                id: tab.id,
                path: tab.path,
                search: tab.search,
                icon: tab.icon,
                label: t(tab.labelKey),
            })),
        [configuration, isAdmin, metadata, section, t],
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
