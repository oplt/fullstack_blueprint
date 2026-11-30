import { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Search, Settings2, ShieldCheck } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { useAuth } from "@/features/identity/useAuth";
import { queryKeys } from "@/lib/queryKeys";
import { cn } from "@/lib/utils";
import {
    listConfigurations,
    listConnections,
    listServers,
    type McpConnection,
    type McpServer,
    type McpServerConfiguration,
} from "./api";
import { McpConfigurationDialog } from "./McpConfigurationDialog";
import { providerPresets } from "./providerCatalog";
import { buildCatalog, connectionStatus, filterCatalog, type CatalogEntry } from "./catalog";
import { McpActivityLog } from "./McpActivityLog";
import { McpConnectionDialog } from "./McpConnectionDialog";
import { McpConnectionDetails } from "./McpConnectionDetails";
import { useMcpRefresh } from "./useMcpConnections";

type View = "connections" | "activity";
type Props = { enabled?: boolean; view?: View };
type CatalogProps = {
    owner: string;
    servers: readonly McpServer[];
    connections: readonly McpConnection[];
    onChanged: () => Promise<void>;
    enabled: boolean;
    isAdmin: boolean;
    configurations: readonly McpServerConfiguration[];
    configurationUnavailable?: boolean;
    onRetryConfiguration?: () => void;
};
const emptyServers: readonly McpServer[] = [];
const emptyConnections: readonly McpConnection[] = [];

function ServiceCard({ entry, onSelect }: { entry: CatalogEntry; onSelect: () => void }) {
    const Icon = entry.icon;
    const status = connectionStatus(entry);
    return (
        <Button
            variant="ghost"
            type="button"
            onClick={onSelect}
            className="h-full w-full min-w-0 flex-col items-start justify-start gap-2 whitespace-normal rounded-md border border-border bg-card p-3 text-left hover:bg-accent"
            aria-label={`${entry.title}, ${status.label}`}
        >
            <span className="flex size-8 shrink-0 items-center justify-center rounded-sm bg-muted text-muted-foreground">
                <Icon aria-hidden="true" className="size-4" />
            </span>
            <span className="break-words text-sm font-semibold text-card-foreground">{entry.title}</span>
            <span className="break-words text-xs text-muted-foreground">{entry.description}</span>
            <span className="mt-auto flex items-center gap-2 text-xs text-muted-foreground">
                <span
                    aria-hidden="true"
                    className={cn("size-1.5 shrink-0 rounded-full", {
                        "bg-success": status.tone === "success",
                        "bg-warning": status.tone === "warning",
                        "bg-muted-foreground": status.tone === "neutral",
                    })}
                />
                {status.label}
            </span>
        </Button>
    );
}

function ConnectionSecurity() {
    return (
        <footer className="flex items-start gap-3 border-t border-border pt-4">
            <ShieldCheck aria-hidden="true" className="mt-1 size-4 shrink-0 text-success" />
            <div className="min-w-0">
                <p className="text-sm font-semibold">Connection security</p>
                <p className="text-xs text-muted-foreground">
                    Tool permissions and approvals are controlled per connection.
                </p>
            </div>
        </footer>
    );
}

// Choose one dialog surface without nesting credential and configuration forms.
// eslint-disable-next-line complexity
function SelectedService({
    entry,
    owner,
    enabled,
    isAdmin,
    close,
    onChanged,
    onConfigured,
    onConnected,
}: {
    entry: CatalogEntry;
    owner: string;
    enabled: boolean;
    isAdmin: boolean;
    close: () => void;
    onChanged: () => Promise<void>;
    onConfigured: (name: string) => Promise<void>;
    onConnected: (name: string) => Promise<void>;
}) {
    const [mode, setMode] = useState<"manage" | "connect" | "configure">(
        isAdmin && !entry.server && !entry.connection ? "configure" : "manage",
    );
    if (mode === "configure" && isAdmin) {
        return (
            <McpConfigurationDialog
                title={entry.title}
                providerId={entry.providerId}
                existing={entry.configuration}
                enabled={enabled}
                onClose={close}
                onSaved={async (name) => {
                    await onConfigured(name);
                    setMode("manage");
                }}
            />
        );
    }
    if (entry.connection) {
        return (
            <Dialog open onOpenChange={(open) => !open && close()}>
                <DialogContent className="sm:max-w-2xl">
                    <DialogHeader>
                        <DialogTitle>{entry.title}</DialogTitle>
                        <DialogDescription>Manage your connection, permissions and activity.</DialogDescription>
                    </DialogHeader>
                    {isAdmin && entry.configuration && (
                        <Button variant="outline" type="button" onClick={() => setMode("configure")}>
                            <Settings2 /> Edit server configuration
                        </Button>
                    )}
                    <McpConnectionDetails
                        owner={owner}
                        connection={entry.connection}
                        server={entry.server}
                        onChanged={onChanged}
                    />
                </DialogContent>
            </Dialog>
        );
    }
    if (entry.server && (!isAdmin || mode === "connect")) {
        return (
            <McpConnectionDialog
                server={entry.server}
                open
                onOpenChange={(open) => !open && close()}
                onCompleted={() => {
                    void onConnected(entry.server!.name);
                }}
            />
        );
    }
    if (entry.server && isAdmin) {
        const preset = providerPresets[entry.providerId ?? "custom"] ?? providerPresets.custom;
        return (
            <Dialog open onOpenChange={(open) => !open && close()}>
                <DialogContent>
                    <DialogHeader>
                        <DialogTitle>{entry.title}</DialogTitle>
                        <DialogDescription>Configure this service or connect your personal account.</DialogDescription>
                    </DialogHeader>
                    <p className="text-sm text-muted-foreground">{preset.credentialHelp}</p>
                    <Button type="button" onClick={() => setMode("connect")}>
                        Connect personal account
                    </Button>
                    {entry.configuration && (
                        <Button type="button" variant="outline" onClick={() => setMode("configure")}>
                            <Settings2 /> Edit server configuration
                        </Button>
                    )}
                </DialogContent>
            </Dialog>
        );
    }
    return (
        <Dialog open onOpenChange={(open) => !open && close()}>
            <DialogContent>
                <DialogHeader>
                    <DialogTitle>{entry.title}</DialogTitle>
                    <DialogDescription>Not configured</DialogDescription>
                </DialogHeader>
                <p className="text-sm text-muted-foreground">
                    {enabled
                        ? "Ask your administrator to configure this service before connecting."
                        : "MCP is currently disabled. Ask your administrator to enable the MCP deployment capability."}
                </p>
                <Button type="button" variant="outline" onClick={close}>
                    Close
                </Button>
            </DialogContent>
        </Dialog>
    );
}

function Catalog({
    owner,
    servers,
    connections,
    configurations,
    onChanged,
    enabled,
    isAdmin,
    configurationUnavailable = false,
    onRetryConfiguration,
}: CatalogProps) {
    const [search, setSearch] = useState("");
    const [selectedId, setSelectedId] = useState<string | null>(null);
    const entries = useMemo(
        () => buildCatalog(servers, connections, configurations),
        [servers, connections, configurations],
    );
    const filtered = filterCatalog(entries, search);
    const selected =
        selectedId === "add-custom"
            ? { id: "add-custom", title: "Custom MCP server", description: "", providerId: "custom", icon: Settings2 }
            : entries.find((entry) => entry.id === selectedId);
    return (
        <div className="flex min-w-0 flex-col gap-4">
            {!enabled && (
                <p role="status" className="text-xs text-muted-foreground">
                    MCP is currently disabled. Enable the deployment capability before saving server settings.
                </p>
            )}
            {configurationUnavailable && (
                <div className="flex flex-wrap items-center gap-2 rounded-md border border-warning/40 bg-warning-soft p-3 text-xs text-muted-foreground">
                    <span className="min-w-0 flex-1">
                        Server configuration storage is unavailable. Personal connections remain available.
                    </span>
                    {onRetryConfiguration && (
                        <Button type="button" variant="outline" size="sm" onClick={onRetryConfiguration}>
                            Retry configuration
                        </Button>
                    )}
                </div>
            )}
            <div className="relative">
                <Search
                    aria-hidden="true"
                    className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground"
                />
                <Input
                    type="search"
                    value={search}
                    onChange={(event) => setSearch(event.target.value)}
                    className="h-10 bg-muted pl-9"
                    placeholder="Search integrations..."
                    aria-label="Search integrations"
                />
            </div>
            {filtered.length ? (
                <div className="grid min-w-0 grid-cols-1 gap-2 @min-[640px]/page-content:grid-cols-2">
                    {filtered.map((entry) => (
                        <ServiceCard key={entry.id} entry={entry} onSelect={() => setSelectedId(entry.id)} />
                    ))}
                </div>
            ) : (
                <p
                    role="status"
                    className="rounded-md border border-dashed border-border p-4 text-sm text-muted-foreground"
                >
                    No integrations match your search.
                </p>
            )}
            <ConnectionSecurity />
            {isAdmin && (
                <Button type="button" variant="outline" onClick={() => setSelectedId("add-custom")}>
                    Add MCP server
                </Button>
            )}
            {selected && (
                <SelectedService
                    key={selected.id}
                    entry={selected}
                    owner={owner}
                    enabled={enabled}
                    isAdmin={isAdmin}
                    close={() => setSelectedId(null)}
                    onChanged={onChanged}
                    onConfigured={async (name) => {
                        await onChanged();
                        setSelectedId(`server:${name}`);
                    }}
                    onConnected={async (name) => {
                        await onChanged();
                        const rows = await listConnections();
                        const connected = rows.find((row) => row.server_name === name && row.status === "connected");
                        if (connected) setSelectedId(`connection:${connected.id}`);
                    }}
                />
            )}
        </div>
    );
}

function Activity({
    owner,
    connections,
    servers,
}: {
    owner: string;
    connections: readonly McpConnection[];
    servers: readonly McpServer[];
}) {
    const [selectedId, setSelectedId] = useState<string | null>(null);
    const selected = connections.find((row) => row.id === selectedId) ?? connections[0];
    if (!selected)
        return (
            <p role="status" className="text-sm text-muted-foreground">
                No connected accounts yet.
            </p>
        );
    return (
        <section aria-label="Connection activity" className="flex min-w-0 flex-col gap-4">
            <div className="flex flex-wrap gap-2">
                {connections.map((row) => (
                    <Button
                        key={row.id}
                        type="button"
                        variant={selected.id === row.id ? "secondary" : "outline"}
                        aria-pressed={selected.id === row.id}
                        onClick={() => setSelectedId(row.id)}
                    >
                        {servers.find((server) => server.name === row.server_name)?.display_name ?? row.server_name}
                    </Button>
                ))}
            </div>
            <McpActivityLog key={selected.id} owner={owner} id={selected.id} />
        </section>
    );
}

// Preserve independent loading/error states for the three scoped queries.
// eslint-disable-next-line complexity
function ConnectedCatalog({ owner, view, isAdmin }: { owner: string; view: View; isAdmin: boolean }) {
    const changed = useMcpRefresh(owner);
    const servers = useQuery({
        queryKey: queryKeys.mcp.servers(owner),
        queryFn: ({ signal }) => listServers(signal),
        staleTime: 30_000,
    });
    const connections = useQuery({
        queryKey: queryKeys.mcp.connections(owner),
        queryFn: ({ signal }) => listConnections(signal),
        staleTime: 15_000,
    });
    const configurations = useQuery({
        queryKey: ["mcp", owner, "configurations"],
        queryFn: ({ signal }) => listConfigurations(signal),
        enabled: isAdmin && view === "connections",
        staleTime: 0,
        retry: false,
    });
    const needsConfiguration = isAdmin && view === "connections";
    const configurationUnavailable = needsConfiguration && configurations.isError;
    const canConfigure = needsConfiguration && configurations.isSuccess;
    const loading = servers.isPending || connections.isPending || (needsConfiguration && configurations.isPending);
    if (loading) return <p role="status">Loading integrations…</p>;
    if (servers.isError || connections.isError) {
        return (
            <div role="alert" className="flex flex-wrap items-center gap-3">
                Integrations could not be loaded.
                <Button
                    type="button"
                    variant="outline"
                    onClick={() => {
                        void servers.refetch();
                        void connections.refetch();
                    }}
                >
                    Retry
                </Button>
            </div>
        );
    }
    if (view === "activity") return <Activity owner={owner} connections={connections.data} servers={servers.data} />;
    return (
        <Catalog
            owner={owner}
            servers={servers.data}
            connections={connections.data}
            configurations={isAdmin ? (configurations.data ?? []) : []}
            isAdmin={canConfigure}
            enabled
            onChanged={changed}
            configurationUnavailable={configurationUnavailable}
            onRetryConfiguration={() => void configurations.refetch()}
        />
    );
}

export default function McpConnectionsPanel({ enabled = true, view = "connections" }: Props) {
    const { currentUser, isAdmin } = useAuth();
    if (!currentUser) return <p role="status">Sign in to manage integrations.</p>;
    if (!enabled) {
        if (view === "activity") return <p role="status">MCP is currently disabled.</p>;
        return (
            <Catalog
                owner={currentUser.id}
                servers={emptyServers}
                connections={emptyConnections}
                configurations={[]}
                isAdmin={isAdmin}
                enabled={false}
                onChanged={async () => {}}
            />
        );
    }
    return <ConnectedCatalog key={`${currentUser.id}:${view}`} owner={currentUser.id} isAdmin={isAdmin} view={view} />;
}
