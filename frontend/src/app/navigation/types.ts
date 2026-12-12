import type { LucideIcon } from "lucide-react";

import type { CapabilityId } from "@/app/configuration";

/** Top-level sidebar grouping. */
export type NavigationGroupId = "workspace" | "management";

/**
 * Metadata a module registers to appear in the application navigation.
 *
 * Parents may expose their children as a collapsible submenu. A parent without
 * its own capability is only rendered while at least one child is available.
 */
export type NavigationItem = {
    id: string;
    labelKey: string;
    icon: LucideIcon;
    group: NavigationGroupId;
    order: number;
    path?: string;
    capability?: CapabilityId;
    serverFeature?: string;
    /** Any-of server feature names that also reveal this item. */
    featureAny?: readonly string[];
    adminOnly?: boolean;
    requiresProject?: boolean;
    /** Additional prefixes used to keep a section active on nested pages. */
    matchPrefixes?: readonly string[];
    children?: readonly NavigationItem[];
};

/** Navigation metadata resolved against capabilities, role and locale. */
export type ResolvedNavigationItem = {
    id: string;
    label: string;
    icon: LucideIcon;
    path: string;
    active: boolean;
    children?: ResolvedNavigationItem[];
};
