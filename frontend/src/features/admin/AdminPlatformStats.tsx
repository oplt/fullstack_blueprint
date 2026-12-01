import { Puzzle, Flag, Mail, Tag } from "lucide-react";
import type { EmailTemplate } from "@/features/notifications/emailTemplatesApi";
import type { FeatureFlag } from "@/features/admin/featureFlagsApi";
import type { SubscriptionPlan } from "@/features/billing/api";
import { MetricGrid } from "../../components/Metrics";
import { StatCard } from "../../components/Metrics";
import type { ConfigDraft } from "./platformAdminModel";

export function AdminPlatformStats({
    config,
    plans,
    flags,
    templates,
}: {
    config: ConfigDraft;
    plans: SubscriptionPlan[];
    flags: FeatureFlag[];
    templates: EmailTemplate[];
}) {
    return (
        <MetricGrid columns={4} className="@min-[640px]/page-content:grid-cols-4">
            <StatCard
                label="Enabled modules"
                value={Object.values(config.module_states).filter(Boolean).length}
                description="Modules currently exposed by the selected pack and overrides"
                icon={<Puzzle />}
            />
            <StatCard
                label="Subscription plans"
                value={plans.length}
                description="Commercial tiers available across the platform"
                icon={<Tag />}
                color="secondary"
            />
            <StatCard
                label="Feature flags"
                value={flags.length}
                description="Flags available for rollout and experimentation"
                icon={<Flag />}
                color="success"
            />
            <StatCard
                label="Email templates"
                value={templates.length}
                description="Transactional templates ready for automated delivery"
                icon={<Mail />}
                color="warning"
            />
        </MetricGrid>
    );
}
