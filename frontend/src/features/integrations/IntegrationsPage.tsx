import { Plug } from "lucide-react";
import { PageHeader, PageShell } from "@/components/PageLayout";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle, DialogTrigger } from "@/components/ui/dialog";
import { QueryErrorAlert } from "@/components/ui/QueryBoundary";
import { Tabs, TabsList, TabsPanel, TabsTrigger } from "@/components/ui/tabs";
import { MessagingSettings } from "@/features/messaging";
import McpConnectionsPanel from "./mcp/McpConnectionsPanel";
import { ApiKeysSection, BillingSection, FlagsSection, WebhooksSection } from "./PlatformSections";
import { usePlatformView, type PlatformModel } from "./usePlatformView";

function WorkspaceSettings({ m, messagingEnabled }: { m: PlatformModel; messagingEnabled: boolean }) {
    return (
        <Dialog>
            <DialogTrigger
                render={<Button type="button" variant="ghost" size="icon" aria-label="Workspace integration settings" />}
            >
                <Plug aria-hidden="true" />
            </DialogTrigger>
            <DialogContent className="max-w-wide">
                <DialogHeader>
                    <DialogTitle>Workspace integration settings</DialogTitle>
                    <DialogDescription>Manage messaging bridges and other platform capabilities.</DialogDescription>
                </DialogHeader>
                {messagingEnabled ? (
                    <MessagingSettings />
                ) : (
                    <p className="text-sm text-muted-foreground">
                        Messaging bridges are disabled. Ask your administrator to enable messaging.
                    </p>
                )}
                {m.enabled.billing && <BillingSection m={m} />}
                {m.enabled.flags && <FlagsSection m={m} />}
            </DialogContent>
        </Dialog>
    );
}

function IntegrationTabs({ m, mcpEnabled }: { m: PlatformModel; mcpEnabled: boolean }) {
    return (
        <Tabs defaultValue="connections" className="gap-4">
            <TabsList
                variant="line"
                aria-label="Integration sections"
                className="h-auto w-full justify-start overflow-x-auto rounded-none border-b border-border px-0 pb-2"
            >
                <TabsTrigger value="connections" className="flex-none px-2">Connections</TabsTrigger>
                <TabsTrigger value="api-keys" className="flex-none px-2">API keys</TabsTrigger>
                <TabsTrigger value="webhooks" className="flex-none px-2">Webhooks</TabsTrigger>
                <TabsTrigger value="activity" className="flex-none px-2">Activity</TabsTrigger>
            </TabsList>
            <TabsPanel value="connections"><McpConnectionsPanel enabled={mcpEnabled} /></TabsPanel>
            <TabsPanel value="api-keys">
                {m.enabled.apiKeys ? <ApiKeysSection m={m} /> : <p role="status">API keys are disabled.</p>}
            </TabsPanel>
            <TabsPanel value="webhooks">
                {m.enabled.webhooks ? <WebhooksSection m={m} /> : <p role="status">Webhooks are disabled.</p>}
            </TabsPanel>
            <TabsPanel value="activity"><McpConnectionsPanel enabled={mcpEnabled} view="activity" /></TabsPanel>
        </Tabs>
    );
}

export default function IntegrationsPage() {
    const m = usePlatformView();
    const metadata = m.metadataQuery.data;
    if (m.metadataQuery.isLoading) {
        return <PageShell width="wide"><p role="status">Loading integrations…</p></PageShell>;
    }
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
            <section aria-label="Integrations" className="flex min-w-0 flex-col gap-3 rounded-lg border border-border bg-card p-4">
                <PageHeader
                    dense
                    className="flex-row items-start"
                    title="Integrations"
                    description="Connect external services to your AI workspace."
                    actions={<WorkspaceSettings m={m} messagingEnabled={metadata.available_features.includes("messaging")} />}
                />
                <IntegrationTabs m={m} mcpEnabled={metadata.available_features.includes("mcp")} />
            </section>
        </PageShell>
    );
}
