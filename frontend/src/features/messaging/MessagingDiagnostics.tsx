import { useQuery } from "@tanstack/react-query";
import { messagingApi } from "@/api/messaging";
import { safeCode } from "./messagingModel";

export function MessagingDiagnostics({ userId }: { userId: string }) {
    const query = useQuery({
        queryKey: ["messaging", "diagnostics", userId],
        queryFn: ({ signal }) => messagingApi.diagnostics(signal),
        refetchInterval: 30_000,
        refetchIntervalInBackground: false,
    });
    if (query.isPending) return <p role="status">Loading queue diagnostics…</p>;
    if (query.isError) return <p role="alert">Queue diagnostics could not be loaded.</p>;
    return (
        <section aria-label="Queue diagnostics" className="grid gap-3">
            <h3>Queue diagnostics</h3>
            <p className="text-sm text-muted-foreground">
                Deployment-wide aggregates. Message contents and account identities are excluded.
            </p>
            <p>Oldest queued message: {query.data.oldest_queued_seconds} seconds</p>
            <ul>
                {query.data.counts.map((item) => (
                    <li key={item.status}>
                        {safeCode(item.status)}: {item.count}
                    </li>
                ))}
            </ul>
            <h4>Failures from jobs created in the last 24 hours</h4>
            {query.data.failures_last_24_hours.length ? (
                <ul>
                    {query.data.failures_last_24_hours.map((item) => (
                        <li key={item.code}>
                            {safeCode(item.code)}: {item.count}
                        </li>
                    ))}
                </ul>
            ) : (
                <p>No failures recorded.</p>
            )}
        </section>
    );
}
