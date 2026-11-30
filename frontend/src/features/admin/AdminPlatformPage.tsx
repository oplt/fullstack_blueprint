import { useQuery } from "@tanstack/react-query";
import { getPlatformConfig } from "@/features/platform/api";
import { listAdminEmailTemplates } from "@/features/notifications/emailTemplatesApi";
import { listAdminFeatureFlags } from "@/features/admin/featureFlagsApi";
import { listAdminPlans } from "@/features/billing/api";
import type { EmailTemplate } from "@/features/notifications/emailTemplatesApi";
import type { FeatureFlag } from "@/features/admin/featureFlagsApi";
import type { PlatformConfig } from "@/features/platform/api";
import type { SubscriptionPlan } from "@/features/billing/api";
import { queryKeys } from "../../lib/queryKeys";
import { AdministrationTabs } from "../../app/AdministrationTabs";
import { useTabQueryParam } from "../../app/searchParams";
import { PageHeader, PageShell, PageTabs, Stack, TabsPanel } from "../../components/PageLayout";
import { QueryErrorAlert } from "../../components/ui/QueryBoundary";
import { usePlatformAdminContent } from "./usePlatformAdminContent";
import { AdminPlatformStats } from "./AdminPlatformStats";
import { CloneConfigSection } from "./CloneConfigSection";
import { FlagsSection } from "./FlagsSection";
import { PlansSection } from "./PlansSection";
import { TemplatesSection } from "./TemplatesSection";

type AdminPlatformTab = "configuration" | "plans" | "flags" | "templates";

const ADMIN_PLATFORM_TABS: ReadonlyArray<{ value: AdminPlatformTab; label: string }> = [
    { value: "configuration", label: "Configuration" },
    { value: "plans", label: "Plans" },
    { value: "flags", label: "Feature flags" },
    { value: "templates", label: "Email templates" },
];
const ADMIN_PLATFORM_TAB_VALUES = ["configuration", "plans", "flags", "templates"] as const;

function AdminPlatformContent({
    config,
    plans,
    flags,
    templates,
}: {
    config: PlatformConfig;
    plans: SubscriptionPlan[];
    flags: FeatureFlag[];
    templates: EmailTemplate[];
}) {
    const model = usePlatformAdminContent(config, plans, flags, templates);
    const [tab, setTab] = useTabQueryParam<AdminPlatformTab>(ADMIN_PLATFORM_TAB_VALUES, "configuration");
    return (
        <PageShell width="wide">
            <AdministrationTabs />
            <PageHeader
                title="Platform administration"
                description="Manage platform configuration, plans, flags, and templates."
            />
            <AdminPlatformStats config={model.configDraft} plans={plans} flags={flags} templates={templates} />
            <PageTabs
                value={tab}
                onChange={setTab}
                tabs={[...ADMIN_PLATFORM_TABS]}
                ariaLabel="Platform administration panels"
                className="mb-0"
            >
                <TabsPanel value="configuration" keepMounted>
                    <CloneConfigSection source={config} model={model} />
                </TabsPanel>
                <TabsPanel value="plans" keepMounted>
                    <PlansSection plans={plans} model={model} />
                </TabsPanel>
                <TabsPanel value="flags" keepMounted>
                    <FlagsSection flags={flags} model={model} />
                </TabsPanel>
                <TabsPanel value="templates" keepMounted>
                    <TemplatesSection templates={templates} model={model} />
                </TabsPanel>
            </PageTabs>
        </PageShell>
    );
}

type AdminQuery = { data: unknown; error: Error | null; refetch: () => Promise<unknown> };

function AdminPlatformLoading() {
    return (
        <PageShell width="wide">
            <div className="flex flex-col gap-4">
                <div className="h-24 animate-pulse rounded-md bg-muted" />
                <div className="h-24 animate-pulse rounded-md bg-muted" />
                <div className="h-24 animate-pulse rounded-md bg-muted" />
            </div>
        </PageShell>
    );
}

function AdminPlatformErrors({
    config,
    plans,
    flags,
    templates,
}: {
    config: AdminQuery;
    plans: AdminQuery;
    flags: AdminQuery;
    templates: AdminQuery;
}) {
    const entries = [
        {
            missing: !config.data,
            error: config.error ?? new Error("Failed to load platform configuration."),
            fallback: "Failed to load platform configuration.",
            title: "Configuration",
            retry: () => void config.refetch(),
        },
        {
            missing: !plans.data,
            error: plans.error ?? new Error("Failed to load subscription plans."),
            fallback: "Failed to load subscription plans.",
            title: "Plans",
            retry: () => void plans.refetch(),
        },
        {
            missing: !flags.data,
            error: flags.error ?? new Error("Failed to load feature flags."),
            fallback: "Failed to load feature flags.",
            title: "Feature flags",
            retry: () => void flags.refetch(),
        },
        {
            missing: !templates.data,
            error: templates.error ?? new Error("Failed to load email templates."),
            fallback: "Failed to load email templates.",
            title: "Email templates",
            retry: () => void templates.refetch(),
        },
    ];
    return (
        <PageShell width="wide">
            <AdministrationTabs />
            <Stack gap="sm">
                {entries
                    .filter((entry) => entry.missing)
                    .map((entry) => (
                        <QueryErrorAlert
                            key={entry.title}
                            error={entry.error}
                            fallback={entry.fallback}
                            title={entry.title}
                            onRetry={entry.retry}
                        />
                    ))}
            </Stack>
        </PageShell>
    );
}

export default function AdminPlatformPage() {
    const config = useQuery({
        queryKey: queryKeys.platform.admin.config,
        queryFn: ({ signal }) => getPlatformConfig({ signal }),
    });
    const plans = useQuery({
        queryKey: queryKeys.platform.admin.plans,
        queryFn: ({ signal }) => listAdminPlans({ signal }),
    });
    const flags = useQuery({
        queryKey: queryKeys.platform.admin.featureFlags,
        queryFn: ({ signal }) => listAdminFeatureFlags({ signal }),
    });
    const templates = useQuery({
        queryKey: queryKeys.platform.admin.emailTemplates,
        queryFn: ({ signal }) => listAdminEmailTemplates({ signal }),
    });
    if ([config, plans, flags, templates].some((query) => query.isLoading)) return <AdminPlatformLoading />;
    if (!config.data || !plans.data || !flags.data || !templates.data)
        return <AdminPlatformErrors config={config} plans={plans} flags={flags} templates={templates} />;
    return (
        <AdminPlatformContent config={config.data} plans={plans.data} flags={flags.data} templates={templates.data} />
    );
}
