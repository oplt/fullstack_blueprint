import type { EmailTemplate } from "@/features/notifications/emailTemplatesApi";
import type { FeatureFlag } from "@/features/admin/featureFlagsApi";
import type { PlatformConfig } from "@/features/platform/api";
import type { SubscriptionPlan } from "@/features/billing/api";
import type { FlagDraft, PlanDraft, TemplateDraft } from "./usePlatformAdminMutations";

export function buildConfigDraft(config: PlatformConfig) {
    return {
        app_name: config.app_name,
        core_domain_singular: config.core_domain_singular,
        core_domain_plural: config.core_domain_plural,
        module_pack: config.module_pack,
        module_states: Object.fromEntries(config.module_catalog.map((item) => [item.key, item.enabled])),
        mfa_enabled: config.mfa_enabled,
    };
}
export type ConfigDraft = ReturnType<typeof buildConfigDraft>;

export function buildPlanDrafts(plans: SubscriptionPlan[]) {
    return Object.fromEntries(
        plans.map((plan) => [
            plan.id,
            {
                name: plan.name,
                description: plan.description ?? "",
                price_cents: String(plan.price_cents),
                interval: plan.interval,
                is_active: plan.is_active,
                is_default: plan.is_default,
                features: plan.features.join(", "),
            },
        ]),
    ) as Record<string, PlanDraft>;
}
export function buildFlagDrafts(flags: FeatureFlag[]) {
    return Object.fromEntries(
        flags.map((flag) => [
            flag.id,
            {
                name: flag.name,
                description: flag.description ?? "",
                module_key: flag.module_key ?? "",
                is_enabled: flag.is_enabled,
                rollout_percentage: String(flag.rollout_percentage),
            },
        ]),
    ) as Record<string, FlagDraft>;
}
export function buildTemplateDrafts(templates: EmailTemplate[]) {
    return Object.fromEntries(
        templates.map((template) => [
            template.id,
            {
                name: template.name,
                subject_template: template.subject_template,
                html_template: template.html_template,
                text_template: template.text_template ?? "",
                is_active: template.is_active,
            },
        ]),
    ) as Record<string, TemplateDraft>;
}

export function reconcileConfigDraft<T extends Record<string, unknown>>(current: T, oldServer: T, newServer: T): T {
    if (Object.keys(oldServer).every((key) => oldServer[key] === current[key])) return newServer;
    return current;
}

export function reconcileRecordDrafts<T extends Record<string, unknown>>(
    current: Record<string, T>,
    oldServer: Record<string, T>,
    newServer: Record<string, T>,
): Record<string, T> {
    const next: Record<string, T> = { ...current };
    for (const [id, draft] of Object.entries(newServer)) {
        const old = oldServer[id];
        const existing = current[id];
        if (old && existing && Object.keys(old).some((key) => old[key] !== existing[key])) continue;
        next[id] = draft;
    }
    return next;
}
