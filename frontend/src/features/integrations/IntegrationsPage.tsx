import { Zap, Flag, KeyRound, Webhook } from "lucide-react";
import { SettingsTabs } from "../../app/SettingsTabs";
import { PageShell } from "../../components/PageLayout";
import { MetricGrid } from "../../components/Metrics";
import { QueryErrorAlert } from "../../components/ui/QueryBoundary";
import { StatCard } from "../../components/Metrics";
import { ApiKeysSection, BillingSection, FlagsSection, WebhooksSection } from "./PlatformSections";
import { usePlatformView, type PlatformModel } from "./usePlatformView";

function PlatformMetrics({ m }: { m: PlatformModel }) {
    return (
        <MetricGrid columns={4}>
            <StatCard
                label="Current plan"
                value={m.subscriptionQuery.data?.plan.name ?? "No plan"}
                description="Subscription tier currently selected"
                icon={<Zap />}
                loading={m.enabled.billing && m.subscriptionQuery.isLoading}
            />
            <StatCard
                label="API keys"
                value={m.apiKeysQuery.data?.length ?? 0}
                description="Developer credentials available"
                icon={<KeyRound />}
                color="secondary"
            />
            <StatCard
                label="Webhooks"
                value={m.webhooksQuery.data?.length ?? 0}
                description="Outbound delivery endpoints configured"
                icon={<Webhook />}
                color="warning"
            />
            <StatCard
                label="Feature flags"
                value={m.flagsQuery.data?.filter((f) => f.effective_enabled).length ?? 0}
                description="Flags currently enabled for your account"
                icon={<Flag />}
                color="success"
            />
        </MetricGrid>
    );
}

function PlatformSectionsList({ m }: { m: PlatformModel }) {
    return (
        <>
            {m.enabled.billing && <BillingSection m={m} />}
            {m.enabled.apiKeys && <ApiKeysSection m={m} />}
            {m.enabled.webhooks && <WebhooksSection m={m} />}
            {m.enabled.flags && <FlagsSection m={m} />}
        </>
    );
}

export default function IntegrationsPage() {
    const m = usePlatformView();
    const metadata = m.metadataQuery.data;
    if (m.metadataQuery.isLoading)
        return (
            <div className="grid min-h-screen place-items-center">
                <div className="animate-pulse rounded-md bg-muted rounded-lg" />
            </div>
        );
    if (!metadata)
        return (
            <PageShell width="wide">
                <SettingsTabs />
                <QueryErrorAlert
                    error={m.metadataQuery.error ?? new Error("Failed to load platform metadata.")}
                    fallback="Failed to load platform metadata."
                    onRetry={() => void m.metadataQuery.refetch()}
                />
            </PageShell>
        );
    const visible = metadata.module_catalog.filter((item) => item.user_visible && item.enabled);
    return (
        <PageShell width="wide">
            <SettingsTabs />
            <PlatformMetrics m={m} />
            {visible.length === 0 && (
                <div role="alert" className="rounded-lg border border-border p-ui-sm text-body-md">
                    The active module pack does not expose any end-user platform modules right now.
                </div>
            )}
            <PlatformSectionsList m={m} />
        </PageShell>
    );
}
