import { useInfiniteQuery } from "@tanstack/react-query";
import { Button } from "@/components/ui/button";
import { queryKeys } from "@/lib/queryKeys";
import { listActivity } from "./api";

export function McpActivityLog({ owner, id }: { owner: string; id: string }) {
    const query = useInfiniteQuery({
        queryKey: queryKeys.mcp.activity(owner, id),
        initialPageParam: null as string | null,
        queryFn: ({ pageParam, signal }) => listActivity(id, pageParam, signal),
        getNextPageParam: (page) => page.next_cursor ?? undefined,
        staleTime: 0,
    });
    if (query.isPending) return <p role="status">Loading activity…</p>;
    if (!query.data) return <p role="alert">Activity could not be loaded.</p>;
    const entries = query.data.pages.flatMap((page) => page.items);
    return (
        <div className="flex flex-col gap-2">
            <h4>Recent activity</h4>
            {entries.length === 0 ? (
                <p>No activity recorded.</p>
            ) : (
                <ul className="flex flex-col gap-2">
                    {entries.map((entry, index) => (
                        <li
                            key={`${entry.created_at}-${entry.action}-${index}`}
                            className="flex flex-wrap justify-between gap-3"
                        >
                            <span>{entry.action.replace(/^mcp\./, "").replaceAll("_", " ")}</span>
                            <time dateTime={entry.created_at}>{new Date(entry.created_at).toLocaleString()}</time>
                        </li>
                    ))}
                </ul>
            )}
            {query.isFetchNextPageError && <p role="alert">Older activity could not be loaded.</p>}
            {query.hasNextPage && (
                <Button
                    variant="outline"
                    type="button"
                    disabled={query.isFetchingNextPage}
                    onClick={() => void query.fetchNextPage()}
                >
                    {query.isFetchingNextPage ? "Loading…" : "Load older activity"}
                </Button>
            )}
        </div>
    );
}
