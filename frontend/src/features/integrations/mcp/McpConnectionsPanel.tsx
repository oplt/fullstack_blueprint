import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Button } from "@/components/ui/button";
import { SectionCard } from "@/components/Section";
import { useAuth } from "@/features/identity/useAuth";
import { Plug } from "lucide-react";
import { listConnections, listServers, type McpServer } from "./api";
import { McpConnectionDialog } from "./McpConnectionDialog";
import { McpConnectionDetails } from "./McpConnectionDetails";

function Connections({ owner }: { owner: string }) {
    const cache = useQueryClient();
    const [selected, setSelected] = useState<McpServer | null>(null);
    const servers = useQuery({ queryKey: ["mcp", owner, "servers"], queryFn: ({ signal }) => listServers(signal) });
    const connections = useQuery({ queryKey: ["mcp", owner, "connections"], queryFn: ({ signal }) => listConnections(signal) });
    async function refresh() { await cache.invalidateQueries({ queryKey: ["mcp", owner] }); }
    if (servers.isPending || connections.isPending) return <p role="status">Loading MCP connections…</p>;
    if (servers.isError || connections.isError) return <div role="alert">MCP connections could not be loaded. <Button type="button" variant="outline" onClick={() => void refresh()}>Retry</Button></div>;
    const rows = connections.data ?? [];
    const available = (servers.data ?? []).filter(server => !rows.some(row => row.server_name === server.name));
    return <div className="flex flex-col gap-ui-md">
        <p>Personal connections only. Approve read-only tools, then start a new chatbot prompt with <code>mcp: SERVER_NAME your request</code> to use them. Do not include confidential data you do not want sent to the remote service.</p>
        {rows.map(row => <McpConnectionDetails key={row.id} owner={owner} connection={row} onChanged={refresh} />)}
        {available.length === 0 && rows.length === 0 && <p>No servers configured. Ask your administrator to enable a server.</p>}
        {available.map(server => <div key={server.name} className="flex flex-wrap items-center justify-between gap-ui-sm rounded-lg border border-border p-ui-sm">
            <div><h3>{server.name}</h3><p>{server.host}</p></div>
            <Button type="button" variant="outline" onClick={() => setSelected(server)}><Plug /> Connect</Button>
        </div>)}
        {selected && <McpConnectionDialog key={selected.name} server={selected} onCancel={() => setSelected(null)} onConnected={() => { setSelected(null); void refresh(); }} />}
    </div>;
}

export default function McpConnectionsPanel() {
    const { currentUser } = useAuth();
    if (!currentUser) return null;
    return <SectionCard title="AI connections (MCP)" description="Manage trusted external AI tools and permissions.">
        <Connections key={currentUser.id} owner={currentUser.id} />
    </SectionCard>;
}
