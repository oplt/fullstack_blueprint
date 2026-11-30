import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Activity, Coins, Gauge, Hash } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { PageHeader, PageShell } from "@/components/PageLayout";
import { SectionCard } from "@/components/Section";
import { MetricGrid, StatCard } from "@/components/Metrics";
import { PaginationControls } from "@/components/ui/pagination";
import { QueryBoundary } from "@/components/ui/QueryBoundary";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { queryKeys } from "@/lib/queryKeys";
import { QUERY_STALE_TIMES } from "@/lib/queryTiming";
import { listAiRuns, type AiRun } from "@/features/ai/runsApi";

const PAGE_SIZE = 20;

function statusVariant(status: AiRun["status"]): "success" | "destructive" | "secondary" {
    if (status === "completed" || status === "succeeded") return "success";
    if (status === "failed" || status === "error") return "destructive";
    return "secondary";
}

function formatCost(micros: number): string {
    return `$${(micros / 1_000_000).toFixed(4)}`;
}

function formatLatency(run: AiRun): string {
    return run.latency_ms == null ? "—" : `${Math.round(run.latency_ms)} ms`;
}

export default function AiUsagePage() {
    const [offset, setOffset] = useState(0);
    const runs = useQuery({
        queryKey: queryKeys.ai.runs({ offset, limit: PAGE_SIZE }),
        queryFn: ({ signal }) => listAiRuns({ limit: PAGE_SIZE, offset }, { signal }),
        staleTime: QUERY_STALE_TIMES.aiRuns,
    });
    const items = runs.data?.items ?? [];
    const totalTokens = items.reduce((sum, run) => sum + run.total_tokens, 0);
    const totalCost = items.reduce((sum, run) => sum + run.estimated_cost_micros, 0);
    const latencies = items.map((run) => run.latency_ms).filter((value): value is number => value != null);
    const averageLatency = latencies.length
        ? Math.round(latencies.reduce((sum, value) => sum + value, 0) / latencies.length)
        : null;

    return (
        <PageShell width="wide">
            <PageHeader
                title="Usage"
                description="Review generation volume, token consumption, estimated cost and latency."
            />
            <QueryBoundary
                isLoading={runs.isLoading}
                isError={runs.isError}
                error={runs.error}
                onRetry={() => void runs.refetch()}
                errorFallback="Failed to load AI usage."
            >
                <div className="flex flex-col gap-4">
                    <MetricGrid columns={4}>
                        <StatCard label="Runs" value={runs.data?.total ?? 0} icon={<Activity />} />
                        <StatCard
                            label="Tokens (page)"
                            value={totalTokens.toLocaleString()}
                            icon={<Hash />}
                            color="secondary"
                        />
                        <StatCard
                            label="Est. cost (page)"
                            value={formatCost(totalCost)}
                            icon={<Coins />}
                            color="warning"
                        />
                        <StatCard
                            label="Avg latency (page)"
                            value={averageLatency == null ? "—" : `${averageLatency} ms`}
                            icon={<Gauge />}
                            color="success"
                        />
                    </MetricGrid>
                    <SectionCard
                        title="Recent runs"
                        description="Token and cost figures cover the current page of runs."
                    >
                        {items.length === 0 ? (
                            <p role="status" className="text-sm text-muted-foreground">
                                No AI runs have been recorded yet.
                            </p>
                        ) : (
                            <div className="min-w-0 max-w-full overflow-x-auto">
                                <Table density="compact">
                                    <TableHeader>
                                        <TableRow>
                                            <TableHead>When</TableHead>
                                            <TableHead>Provider / model</TableHead>
                                            <TableHead>Status</TableHead>
                                            <TableHead className="text-right">Tokens</TableHead>
                                            <TableHead className="text-right">Cost</TableHead>
                                            <TableHead className="text-right">Latency</TableHead>
                                        </TableRow>
                                    </TableHeader>
                                    <TableBody>
                                        {items.map((run) => (
                                            <TableRow key={run.id}>
                                                <TableCell className="whitespace-nowrap">
                                                    {new Date(run.created_at).toLocaleString()}
                                                </TableCell>
                                                <TableCell className="whitespace-nowrap">
                                                    {run.provider_key}/{run.model_name}
                                                </TableCell>
                                                <TableCell>
                                                    <Badge variant={statusVariant(run.status)}>{run.status}</Badge>
                                                </TableCell>
                                                <TableCell className="text-right tabular-nums">
                                                    {run.total_tokens.toLocaleString()}
                                                </TableCell>
                                                <TableCell className="text-right tabular-nums">
                                                    {formatCost(run.estimated_cost_micros)}
                                                </TableCell>
                                                <TableCell className="text-right tabular-nums">
                                                    {formatLatency(run)}
                                                </TableCell>
                                            </TableRow>
                                        ))}
                                    </TableBody>
                                </Table>
                            </div>
                        )}
                        <PaginationControls
                            count={runs.data?.total ?? 0}
                            page={Math.floor(offset / PAGE_SIZE)}
                            rowsPerPage={PAGE_SIZE}
                            onPageChange={(page) => setOffset(page * PAGE_SIZE)}
                        />
                    </SectionCard>
                </div>
            </QueryBoundary>
        </PageShell>
    );
}
