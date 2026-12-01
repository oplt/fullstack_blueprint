import type { LayoutVariant, CapabilityId } from "@/app/configuration";
export type { LayoutVariant } from "@/app/configuration";

type LayoutRule = { path: string; variant: LayoutVariant; capability?: CapabilityId; childrenOnly?: boolean };

/** Ordered by specificity; the first matching rule wins. */
const rules: readonly LayoutRule[] = [
    { path: "/ai", variant: "saas-dashboard", capability: "ai" },
    { path: "/agent", variant: "ai-conversation", capability: "agent" },
    { path: "/rag", variant: "split-panel-workspace", capability: "rag" },
    { path: "/projects", variant: "split-panel-workspace", capability: "projects", childrenOnly: true },
    { path: "/profile", variant: "settings", capability: "profile" },
    { path: "/admin", variant: "settings", capability: "admin" },
    { path: "/calendar", variant: "full-width-workspace", capability: "calendar" },
    { path: "/meetings", variant: "full-width-workspace", capability: "meetings" },
    { path: "/notifications", variant: "full-width-workspace", capability: "notifications" },
    { path: "/reset-password", variant: "authentication" },
    { path: "/verify-email", variant: "authentication" },
];

function matchesRule(pathname: string, rule: LayoutRule): boolean {
    if (rule.childrenOnly) return pathname.startsWith(`${rule.path}/`);
    return pathname === rule.path || pathname.startsWith(`${rule.path}/`);
}

export function layoutVariantForPath(
    pathname: string,
    overrides: Partial<Record<CapabilityId, LayoutVariant>> = {},
): LayoutVariant {
    if (pathname === "/") return "public-marketing";
    const rule = rules.find((candidate) => matchesRule(pathname, candidate));
    if (!rule) return "saas-dashboard";
    return rule.capability ? (overrides[rule.capability] ?? rule.variant) : rule.variant;
}

export function layoutContentClass(variant: LayoutVariant): string {
    switch (variant) {
        case "full-width-workspace":
        case "split-panel-workspace":
            return "w-full min-w-0 max-w-none px-3 py-3 sm:px-6 sm:py-4";
        case "settings":
            return "w-full min-w-0 max-w-readable px-3 py-3 sm:px-6 sm:py-4";
        case "ai-conversation":
            return "flex h-full min-h-0 flex-col px-0";
        default:
            return "w-full min-w-0 px-3 py-3 sm:px-6 sm:py-4";
    }
}
