import { useLocation } from "react-router-dom";
import { AdministrationTabs } from "@/app/AdministrationTabs";
import { PageHeader, PageShell } from "@/components/PageLayout";
import { Tabs, TabsList, TabsPanel, TabsTrigger } from "@/components/ui/tabs";
import { MessagingSettings } from "@/features/messaging";
import McpConnectionsPanel from "./mcp/McpConnectionsPanel";
import { ApiKeysSection, WebhooksSection } from "./IntegrationsSections";
import { useIntegrationsView, type IntegrationsViewModel } from "./useIntegrationsView";

function IntegrationTabs({ m }: { m: IntegrationsViewModel }) {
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
                <McpConnectionsPanel />
            </TabsPanel>
            <TabsPanel value="messaging">
                <MessagingSettings />
            </TabsPanel>
            <TabsPanel value="api-keys">
                <ApiKeysSection m={m} />
            </TabsPanel>
            <TabsPanel value="webhooks">
                <WebhooksSection m={m} />
            </TabsPanel>
            <TabsPanel value="activity">
                <McpConnectionsPanel view="activity" />
            </TabsPanel>
        </Tabs>
    );
}

export default function IntegrationsPage() {
    const m = useIntegrationsView();
    const { pathname } = useLocation();
    const adminView = pathname.startsWith("/admin/integrations");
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
                <IntegrationTabs m={m} />
            </section>
        </PageShell>
    );
}
