import { useMemo } from "react";
import { useTranslation } from "react-i18next";
import { useLocation } from "react-router-dom";

import { useAuth } from "@/features/identity/useAuth";
import { useCapabilityAvailability } from "@/features/capabilities/hooks";
import { capabilityAvailability, serverStateFromCapabilityAvailability } from "@/lib/capabilities";

import { useApplicationConfiguration } from "../configuration";
import type { ApplicationConfiguration, CapabilityId, ServerCapabilityState } from "../configuration";
import { navigationByGroup } from "./registry";
import type { NavigationItem, ResolvedNavigationItem } from "./types";

type AvailabilityContext = {
    isAdmin: boolean;
    configuration: ApplicationConfiguration;
    server: ServerCapabilityState;
    features: readonly string[];
};

function isItemAvailable(item: NavigationItem, context: AvailabilityContext): boolean {
    if (item.adminOnly && !context.isAdmin) return false;
    if (item.serverFeature && !context.features.includes(item.serverFeature)) return false;
    const capabilityAvailable = item.capability
        ? capabilityAvailability(item.capability, context.configuration, context.server).available
        : true;
    if (item.featureAny) {
        return capabilityAvailable || item.featureAny.some((feature) => context.features.includes(feature));
    }
    return capabilityAvailable;
}

function matchesPrefixes(pathname: string, item: NavigationItem): boolean {
    const prefixes = item.matchPrefixes ?? (item.path ? [item.path] : []);
    return prefixes.some((prefix) => pathname === prefix || pathname.startsWith(`${prefix}/`));
}

function resolveItem(
    item: NavigationItem,
    context: AvailabilityContext,
    pathname: string,
    translate: (key: string) => string,
): ResolvedNavigationItem | undefined {
    if (item.adminOnly && !context.isAdmin) return undefined;
    const childItems = [...(item.children ?? [])].sort((left, right) => left.order - right.order);
    const children = childItems
        .map((child) => resolveItem(child, context, pathname, translate))
        .filter((child): child is ResolvedNavigationItem => child !== undefined);

    if (item.children) {
        if (!children.length) return undefined;
        return {
            id: item.id,
            label: translate(item.labelKey),
            icon: item.icon,
            path: children[0].path,
            active: children.some((child) => child.active),
            children,
        };
    }

    if (!isItemAvailable(item, context) || !item.path) return undefined;
    return {
        id: item.id,
        label: translate(item.labelKey),
        icon: item.icon,
        path: item.path,
        active: matchesPrefixes(pathname, item),
    };
}

function flattenNavigation(items: readonly ResolvedNavigationItem[]): ResolvedNavigationItem[] {
    return items.flatMap((item) => (item.children?.length ? flattenNavigation(item.children) : [item]));
}

function collectPaths(items: readonly ResolvedNavigationItem[], paths: Set<string>): Set<string> {
    for (const item of items) {
        paths.add(item.path);
        if (item.children?.length) collectPaths(item.children, paths);
    }
    return paths;
}

export type ResolvedNavigation = {
    workspace: ResolvedNavigationItem[];
    management: ResolvedNavigationItem[];
    leaves: ResolvedNavigationItem[];
    visiblePaths: ReadonlySet<string>;
    activeLabel?: string;
};

export function useNavigation(): ResolvedNavigation {
    const { isAdmin } = useAuth();
    const { t } = useTranslation();
    const { pathname } = useLocation();
    const configuration = useApplicationConfiguration();
    const { data: metadata } = useCapabilityAvailability();

    return useMemo(() => {
        const context: AvailabilityContext = {
            isAdmin,
            configuration,
            server: serverStateFromCapabilityAvailability(metadata),
            features: metadata?.available_features ?? [],
        };
        const workspace = navigationByGroup("workspace")
            .map((item) => resolveItem(item, context, pathname, t))
            .filter((item): item is ResolvedNavigationItem => item !== undefined);
        const management = navigationByGroup("management")
            .map((item) => resolveItem(item, context, pathname, t))
            .filter((item): item is ResolvedNavigationItem => item !== undefined);
        const leaves = flattenNavigation([...workspace, ...management]);
        const activeLabel = leaves
            .filter((item) => item.active)
            .sort((left, right) => right.path.length - left.path.length)[0]?.label;

        return {
            workspace,
            management,
            leaves,
            visiblePaths: collectPaths([...workspace, ...management], new Set<string>()),
            activeLabel,
        };
    }, [configuration, isAdmin, metadata, pathname, t]);
}

/** Whether a capability is enabled for the current user and deployment. */
export function useCapabilityEnabled(capability: CapabilityId): boolean {
    const configuration = useApplicationConfiguration();
    const { data: metadata } = useCapabilityAvailability();
    return useMemo(
        () =>
            capabilityAvailability(capability, configuration, serverStateFromCapabilityAvailability(metadata))
                .available,
        [capability, configuration, metadata],
    );
}
