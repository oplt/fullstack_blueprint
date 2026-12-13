import type { LucideIcon } from "lucide-react";

/** Top-level sidebar grouping. */
export type NavigationGroupId = "workspace" | "management";

/**
 * Metadata for application navigation.
 *
 * Parents may expose their children as a collapsible submenu. A parent without
 * its own path is only rendered while at least one child is available.
 */
export type NavigationItem = {
    id: string;
    labelKey: string;
    icon: LucideIcon;
    group: NavigationGroupId;
    order: number;
    path?: string;
    /** Any-of server feature names that also reveal this item. */
    adminOnly?: boolean;
    requiresProject?: boolean;
    /** Additional prefixes used to keep a section active on nested pages. */
    matchPrefixes?: readonly string[];
    children?: readonly NavigationItem[];
};

/** Navigation metadata resolved against role and locale. */
export type ResolvedNavigationItem = {
    id: string;
    label: string;
    icon: LucideIcon;
    path: string;
    active: boolean;
    children?: ResolvedNavigationItem[];
};
