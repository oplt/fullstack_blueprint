import { useState } from "react";
import { useInfiniteQuery } from "@tanstack/react-query";
import { Button } from "@/components/ui/button";
import { queryKeys } from "@/lib/queryKeys";
import { listArchivedConnections, type McpConnection, type McpServer } from "./api";
import { McpActivityLog } from "./McpActivityLog";

type Props = { owner: string; connections: readonly McpConnection[]; servers: readonly McpServer[] };
type Accounts = { owner: string; servers: readonly McpServer[] };

export function McpAccountActivity({ owner, connections, servers }: Props) {
    const [archived, setArchived] = useState(false);
    return (
        <section aria-label="Connection activity" className="flex min-w-0 flex-col gap-4">
            <Button
                type="button"
                variant="outline"
                aria-pressed={archived}
                onClick={() => setArchived((value) => !value)}
            >
                Disconnected accounts
            </Button>
            {archived ? (
                <ArchivedAccounts owner={owner} servers={servers} />
            ) : (
                <AccountActivity
                    owner={owner}
                    servers={servers}
                    rows={connections.filter((row) => row.status !== "revoked")}
                    empty="No connected accounts yet."
                />
            )}
        </section>
    );
}

function ArchivedAccounts({ owner, servers }: Accounts) {
    const query = useInfiniteQuery({
        queryKey: [...queryKeys.mcp.connections(owner), "archive"],
        queryFn: ({ pageParam, signal }) => listArchivedConnections(pageParam, signal),
        initialPageParam: null as string | null,
        getNextPageParam: (page) => page.next_cursor ?? undefined,
    });
    if (query.isPending) return <p role="status">Loading disconnected accounts…</p>;
    if (!query.data) return <p role="alert">Disconnected accounts could not be loaded.</p>;
    return (
        <>
            <AccountActivity
                owner={owner}
                servers={servers}
                empty="No disconnected accounts."
                rows={query.data.pages.flatMap((page) => page.items)}
            />
            {query.isFetchNextPageError && <p role="alert">Older accounts could not be loaded.</p>}
            {query.hasNextPage && (
                <Button
                    type="button"
                    variant="outline"
                    disabled={query.isFetchingNextPage}
                    onClick={() => void query.fetchNextPage()}
                >
                    Load more disconnected accounts
                </Button>
            )}
        </>
    );
}

function AccountActivity({
    owner,
    rows,
    servers,
    empty,
}: Accounts & {
    rows: readonly McpConnection[];
    empty: string;
}) {
    const [selectedId, setSelectedId] = useState<string>();
    const selected = rows.find((row) => row.id === selectedId) ?? rows[0];
    if (!selected) return <p role="status">{empty}</p>;
    return (
        <>
            <div className="flex flex-wrap gap-2">
                {rows.map((row) => (
                    <Button
                        key={row.id}
                        type="button"
                        variant={selected.id === row.id ? "secondary" : "outline"}
                        aria-pressed={selected.id === row.id}
                        onClick={() => setSelectedId(row.id)}
                    >
                        {servers.find((server) => server.name === row.server_name)?.display_name ?? row.server_name}
                        {row.label && ` · ${row.label}`}
                    </Button>
                ))}
            </div>
            <McpActivityLog key={selected.id} owner={owner} id={selected.id} />
        </>
    );
}
