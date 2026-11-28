import type { LayoutVariant, CapabilityId } from "@/app/configuration";
export type { LayoutVariant } from "@/app/configuration";

type LayoutRule = { path: string; variant: LayoutVariant; capability?: CapabilityId; childrenOnly?: boolean };

/** Ordered by specificity; the first matching rule wins. */
const rules: readonly LayoutRule[] = [
    { path: "/ai", variant: "ai-conversation", capability: "ai" },
    { path: "/agent", variant: "ai-conversation", capability: "agent" },
    { path: "/rag", variant: "split-panel-workspace", capability: "rag" },
    { path: "/projects", variant: "split-panel-workspace", capability: "projects", childrenOnly: true },
    { path: "/profile", variant: "settings", capability: "profile" },
    { path: "/platform", variant: "settings", capability: "platform" },
    { path: "/admin", variant: "settings", capability: "admin" },
    { path: "/calendar", variant: "full-width-workspace", capability: "calendar" },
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
            return "ui-layout-content ui-layout-content--full";
        case "split-panel-workspace":
            return "ui-layout-content ui-layout-content--split";
        case "settings":
            return "ui-layout-content ui-layout-content--settings";
        case "ai-conversation":
            return "ui-layout-content ui-layout-content--conversation";
        default:
            return "ui-layout-content";
    }
}
