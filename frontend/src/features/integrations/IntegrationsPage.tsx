import { useLocation } from "react-router-dom";
import { AdministrationTabs } from "@/app/AdministrationTabs";
import { PageHeader, PageShell } from "@/components/PageLayout";
import { QueryErrorAlert } from "@/components/ui/QueryBoundary";
import { Tabs, TabsList, TabsPanel, TabsTrigger } from "@/components/ui/tabs";
import { MessagingSettings } from "@/features/messaging";
import McpConnectionsPanel from "./mcp/McpConnectionsPanel";
import { ApiKeysSection, WebhooksSection } from "./IntegrationsSections";
import { useIntegrationsView, type IntegrationsViewModel } from "./useIntegrationsView";

function IntegrationTabs({
    m,
    mcpEnabled,
    messagingEnabled,
}: {
    m: IntegrationsViewModel;
    mcpEnabled: boolean;
    messagingEnabled: boolean;
}) {
    return (
        <Tabs value={m.activeTab} onValueChange={(value) => m.setActiveTab(String(value))} className="gap-4">
            <TabsList
                variant="line"
                aria-label="Integration sections"
                className="h-auto w-full justify-start rounded-none border-b border-border px-0 pb-2"
            >
                <TabsTrigger value="connections" className="flex-none px-2">
                    Connections
                </TabsTrigger>
                <TabsTrigger value="messaging" className="flex-none px-2">
                    Messaging
                </TabsTrigger>
                <TabsTrigger value="api-keys" className="flex-none px-2">
                    API keys
                </TabsTrigger>
                <TabsTrigger value="webhooks" className="flex-none px-2">
                    Webhooks
                </TabsTrigger>
                <TabsTrigger value="activity" className="flex-none px-2">
                    Activity
                </TabsTrigger>
            </TabsList>
            <TabsPanel value="connections">
                <McpConnectionsPanel enabled={mcpEnabled} />
            </TabsPanel>
            <TabsPanel value="messaging">
                {messagingEnabled ? (
                    <MessagingSettings />
                ) : (
                    <p role="status">Messaging bridges are disabled. Ask your administrator to enable messaging.</p>
                )}
            </TabsPanel>
            <TabsPanel value="api-keys">
                {m.enabled.apiKeys ? <ApiKeysSection m={m} /> : <p role="status">API keys are disabled.</p>}
            </TabsPanel>
            <TabsPanel value="webhooks">
                {m.enabled.webhooks ? <WebhooksSection m={m} /> : <p role="status">Webhooks are disabled.</p>}
            </TabsPanel>
            <TabsPanel value="activity">
                <McpConnectionsPanel enabled={mcpEnabled} view="activity" />
            </TabsPanel>
        </Tabs>
    );
}

export default function IntegrationsPage() {
    const m = useIntegrationsView();
    const availability = m.capabilitiesQuery.data;
    const { pathname } = useLocation();
    const adminView = pathname.startsWith("/admin/integrations");
    if (m.capabilitiesQuery.isLoading)
        return (
            <PageShell width="wide">
                <p role="status">Loading integrations…</p>
            </PageShell>
        );
    if (!availability) {
        return (
            <PageShell width="wide">
                <QueryErrorAlert
                    error={m.capabilitiesQuery.error ?? new Error("Failed to load capability availability.")}
                    fallback="Failed to load capability availability."
                    onRetry={() => void m.capabilitiesQuery.refetch()}
                />
            </PageShell>
        );
    }
    return (
        <PageShell width="wide" dense>
            {adminView && <AdministrationTabs />}
            <section
                aria-label="Integrations"
                className="flex min-w-0 flex-col gap-3 rounded-lg border border-border bg-card p-4"
            >
                <PageHeader
                    dense
                    className="flex-row items-start"
                    title="Integrations"
                    description="Connect external services to your AI workspace."
                />
                <IntegrationTabs
                    m={m}
                    mcpEnabled={availability.available_features.includes("mcp")}
                    messagingEnabled={availability.available_features.includes("messaging")}
                />
            </section>
        </PageShell>
    );
}
