import { Plug } from "lucide-react";
import { useLocation } from "react-router-dom";
import { AdministrationTabs } from "@/app/AdministrationTabs";
import { PageHeader, PageShell } from "@/components/PageLayout";
import { Button } from "@/components/ui/button";
import {
    Dialog,
    DialogContent,
    DialogDescription,
    DialogHeader,
    DialogTitle,
    DialogTrigger,
} from "@/components/ui/dialog";
import { QueryErrorAlert } from "@/components/ui/QueryBoundary";
import { Tabs, TabsList, TabsPanel, TabsTrigger } from "@/components/ui/tabs";
import { MessagingSettings } from "@/features/messaging";
import McpConnectionsPanel from "./mcp/McpConnectionsPanel";
import { ApiKeysSection, BillingSection, FlagsSection, WebhooksSection } from "./PlatformSections";
import { usePlatformView, type PlatformModel } from "./usePlatformView";

function WorkspaceSettings({ m }: { m: PlatformModel }) {
    if (!m.enabled.billing && !m.enabled.flags) return null;
    return (
        <Dialog open={m.settingsOpen} onOpenChange={m.setSettingsOpen}>
            <DialogTrigger
                render={
                    <Button type="button" variant="ghost" size="icon" aria-label="Workspace integration settings" />
                }
            >
                <Plug aria-hidden="true" />
            </DialogTrigger>
            <DialogContent className="max-w-wide">
                <DialogHeader>
                    <DialogTitle>Workspace integration settings</DialogTitle>
                    <DialogDescription>Manage billing and platform capabilities.</DialogDescription>
                </DialogHeader>
                {m.enabled.billing && <BillingSection m={m} />}
                {m.enabled.flags && <FlagsSection m={m} />}
            </DialogContent>
        </Dialog>
    );
}

function IntegrationTabs({
    m,
    mcpEnabled,
    messagingEnabled,
}: {
    m: PlatformModel;
    mcpEnabled: boolean;
    messagingEnabled: boolean;
}) {
    return (
        <Tabs value={m.activeTab} onValueChange={(value) => m.setActiveTab(String(value))} className="gap-4">
            <TabsList
                variant="line"
                aria-label="Integration sections"
                className="h-auto w-full justify-start overflow-x-auto rounded-none border-b border-border px-0 pb-2"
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
    const m = usePlatformView();
    const metadata = m.metadataQuery.data;
    const { pathname } = useLocation();
    const adminView = pathname.startsWith("/admin/integrations");
    if (m.metadataQuery.isLoading)
        return (
            <PageShell width="wide">
                <p role="status">Loading integrations…</p>
            </PageShell>
        );
    if (!metadata) {
        return (
            <PageShell width="wide">
                <QueryErrorAlert
                    error={m.metadataQuery.error ?? new Error("Failed to load platform metadata.")}
                    fallback="Failed to load platform metadata."
                    onRetry={() => void m.metadataQuery.refetch()}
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
                    actions={<WorkspaceSettings m={m} />}
                />
                <IntegrationTabs
                    m={m}
                    mcpEnabled={metadata.available_features.includes("mcp")}
                    messagingEnabled={metadata.available_features.includes("messaging")}
                />
            </section>
        </PageShell>
    );
}
