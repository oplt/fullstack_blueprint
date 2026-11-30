import { useMcpRefresh } from "./useMcpConnections";
import { useMemo, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Filter, Plug, Search } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { SectionCard } from "@/components/Section";
import { useAuth } from "@/features/identity/useAuth";
import { queryKeys } from "@/lib/queryKeys";
import { listConnections, listServers, type McpServer } from "./api";
import { McpConnectionDialog } from "./McpConnectionDialog";
import { McpConnectionDetails } from "./McpConnectionDetails";

function ServerCard({ server, onConnect }: { server: McpServer; onConnect: (server: McpServer) => void }) {
    return (
        <article className="flex flex-col justify-between gap-3 rounded-lg border border-border bg-card p-4 sm:flex-row sm:items-center">
            <div className="min-w-0">
                <div className="flex flex-wrap items-center gap-2">
                    <h3 className="text-heading-sm">{server.display_name ?? server.name}</h3>
                    <Badge variant="outline">Available</Badge>
                </div>
                <p className="mt-1 text-xs/4 text-muted-foreground">
                    {server.description || "Administrator-curated read-only tools."}
                </p>
                <div className="mt-2 flex flex-wrap gap-2 text-xs/4 text-muted-foreground">
                    <span>{server.auth === "bearer" ? "Bearer token" : "No credential"}</span>
                    {server.capabilities?.map((capability) => (
                        <Badge key={capability} variant="secondary">
                            {capability}
                        </Badge>
                    ))}
                </div>
            </div>
            <Button type="button" variant="outline" onClick={() => onConnect(server)}>
                <Plug /> Connect
            </Button>
        </article>
    );
}

function Connections({ owner }: { owner: string }) {
    const queryClient = useQueryClient();
    const changed = useMcpRefresh(owner);
    const [selected, setSelected] = useState<McpServer | null>(null);
    const [search, setSearch] = useState("");
    const servers = useQuery({
        queryKey: queryKeys.mcp.servers(owner),
        queryFn: ({ signal }) => listServers(signal),
        staleTime: 60_000,
    });
    const connections = useQuery({
        queryKey: queryKeys.mcp.connections(owner),
        queryFn: ({ signal }) => listConnections(signal),
        staleTime: 15_000,
    });
    const refresh = () => queryClient.invalidateQueries({ queryKey: queryKeys.mcp.all });
    const rows = useMemo(() => connections.data ?? [], [connections.data]);
    const serverByName = useMemo(
        () => new Map((servers.data ?? []).map((server) => [server.name, server])),
        [servers.data],
    );
    const available = useMemo(() => {
        const query = search.trim().toLowerCase();
        return (servers.data ?? [])
            .filter((server) => !rows.some((row) => row.server_name === server.name))
            .filter((server) => {
                if (!query) return true;
                return `${server.display_name ?? ""} ${server.name} ${server.description}`
                    .toLowerCase()
                    .includes(query);
            });
    }, [rows, search, servers.data]);

    if (servers.isPending || connections.isPending) return <p role="status">Loading MCP connections…</p>;
    if (servers.isError || connections.isError)
        return (
            <div role="alert" className="flex flex-wrap items-center gap-3">
                MCP connections could not be loaded.
                <Button type="button" variant="outline" onClick={() => void refresh()}>
                    Retry
                </Button>
            </div>
        );
    return (
        <div className="flex flex-col gap-6">
            <div className="flex flex-col gap-3 rounded-lg border border-border bg-muted/20 p-4">
                <div className="flex items-start gap-3">
                    <Filter aria-hidden="true" className="mt-1 size-4 text-muted-foreground" />
                    <div>
                        <p className="font-medium">Personal AI connections</p>
                        <p className="text-xs/4 text-muted-foreground">
                            Choose a configured service, verify it, then approve only the read-only tools you need.
                            External data leaves Blueprint when a tool is used.
                        </p>
                    </div>
                </div>
                <div className="relative max-w-md">
                    <Search
                        aria-hidden="true"
                        className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground"
                    />
                    <Input
                        value={search}
                        onChange={(event) => setSearch(event.target.value)}
                        className="pl-9"
                        placeholder="Search available services"
                        aria-label="Search available MCP services"
                    />
                </div>
            </div>
            {rows.length > 0 && (
                <section aria-labelledby="mcp-connected-heading" className="flex flex-col gap-3">
                    <div>
                        <h2 id="mcp-connected-heading" className="text-heading-md">
                            Connected accounts
                        </h2>
                        <p className="text-xs/4 text-muted-foreground">
                            Personal credentials and approvals are isolated to this account.
                        </p>
                    </div>
                    {rows.map((row) => (
                        <McpConnectionDetails
                            key={row.id}
                            owner={owner}
                            connection={row}
                            server={serverByName.get(row.server_name)}
                            onChanged={changed}
                        />
                    ))}
                </section>
            )}
            <section aria-labelledby="mcp-available-heading" className="flex flex-col gap-3">
                <div>
                    <h2 id="mcp-available-heading" className="text-heading-md">
                        Available services
                    </h2>
                    <p className="text-xs/4 text-muted-foreground">
                        Only services configured and trusted by an administrator appear here.
                    </p>
                </div>
                {available.length === 0 ? (
                    <p className="rounded-md border border-dashed border-border p-4 text-xs/4 text-muted-foreground">
                        {rows.length
                            ? "You are connected to every matching service."
                            : "No matching services are configured."}
                    </p>
                ) : (
                    available.map((server) => <ServerCard key={server.name} server={server} onConnect={setSelected} />)
                )}
            </section>
            {selected && (
                <McpConnectionDialog
                    server={selected}
                    open={true}
                    onOpenChange={(open) => !open && setSelected(null)}
                    onCompleted={() => {
                        setSelected(null);
                        void refresh();
                    }}
                />
            )}
        </div>
    );
}

export default function McpConnectionsPanel() {
    const { currentUser } = useAuth();
    if (!currentUser) return null;
    return (
        <SectionCard
            title="AI connections (MCP)"
            description="Connect trusted, read-only AI tools without exposing credentials to the browser cache."
        >
            <Connections key={currentUser.id} owner={currentUser.id} />
        </SectionCard>
    );
}
