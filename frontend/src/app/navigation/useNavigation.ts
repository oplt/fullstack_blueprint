import { useMemo } from "react";
import { useTranslation } from "react-i18next";
import { useLocation } from "react-router-dom";

import { useAuth } from "@/features/identity/useAuth";

import { navigationByGroup } from "./registry";
import type { NavigationItem, ResolvedNavigationItem } from "./types";

type AvailabilityContext = { isAdmin: boolean };

function isItemAvailable(item: NavigationItem, context: AvailabilityContext): boolean {
    return !item.adminOnly || context.isAdmin;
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

    return useMemo(() => {
        const context: AvailabilityContext = {
            isAdmin,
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
    }, [isAdmin, pathname, t]);
}
