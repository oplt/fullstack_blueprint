import { useQuery } from "@tanstack/react-query";
import { queryKeys } from "@/lib/queryKeys";
import { listActivity } from "./api";

export function McpActivityLog({ owner, id }: { owner: string; id: string }) {
    const query = useQuery({
        queryKey: queryKeys.mcp.activity(owner, id),
        queryFn: ({ signal }) => listActivity(id, signal),
        staleTime: 0,
    });
    if (query.isPending) return <p role="status">Loading activity…</p>;
    if (query.isError) return <p role="alert">Activity could not be loaded.</p>;
    return (
        <div className="flex flex-col gap-ui-xs">
            <h4>Recent activity</h4>
            {query.data.length === 0 ? (
                <p>No activity recorded.</p>
            ) : (
                <ul className="flex flex-col gap-ui-xs">
                    {query.data.map((entry, index) => (
                        <li
                            key={`${entry.created_at}-${entry.action}-${index}`}
                            className="flex flex-wrap justify-between gap-ui-sm"
                        >
                            <span>{entry.action}</span>
                            <time dateTime={entry.created_at}>{new Date(entry.created_at).toLocaleString()}</time>
                        </li>
                    ))}
                </ul>
            )}
        </div>
    );
}
