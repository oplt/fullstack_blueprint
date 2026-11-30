import { useMutation, useQuery } from "@tanstack/react-query";
import { CheckCircle2, Cpu, FlaskConical, RefreshCw, Server } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { PageHeader, PageShell } from "@/components/PageLayout";
import { SectionCard } from "@/components/Section";
import { MetricGrid, StatCard } from "@/components/Metrics";
import { QueryBoundary } from "@/components/ui/QueryBoundary";
import { StatusDot } from "@/components/ui/StatusDot";
import { notify } from "@/lib/notify";
import { queryKeys } from "@/lib/queryKeys";
import { QUERY_STALE_TIMES } from "@/lib/queryTiming";
import { getQueryErrorMessage } from "@/lib/queryErrors";
import {
    listProviders,
    testProvider,
    type AiProviderDescriptor,
    type AiProviderTestResponse,
} from "@/features/ai/providersApi";

function ProviderBadges({ provider }: { provider: AiProviderDescriptor }) {
    return (
        <div className="flex flex-wrap items-center gap-2">
            <span className="inline-flex items-center gap-1.5 text-sm">
                <StatusDot tone={provider.available ? "success" : "warning"} />
                {provider.available ? "Available" : "Not configured"}
            </span>
            {provider.supports_generation && <Badge variant="secondary">Generation</Badge>}
            {provider.supports_embeddings && <Badge variant="outline">Embeddings</Badge>}
            {(provider.capabilities ?? []).map((capability) => (
                <Badge key={capability} variant="outline">
                    {capability}
                </Badge>
            ))}
        </div>
    );
}

function ProviderTestResult({ result }: { result: AiProviderTestResponse }) {
    const models = result.models ?? [];
    return (
        <div role="status" className="rounded-md border border-border bg-muted/20 p-3 text-sm">
            <div className="flex flex-wrap items-center gap-2">
                {result.reachable ? (
                    <CheckCircle2 className="text-success-deep" aria-hidden="true" />
                ) : (
                    <StatusDot tone="danger" />
                )}
                <span>{result.reachable ? "Reachable" : "Unreachable"}</span>
                {result.latency_ms != null && <span className="text-muted-foreground">{result.latency_ms} ms</span>}
            </div>
            {models.length > 0 && (
                <p className="mt-2 break-words text-muted-foreground">Models: {models.slice(0, 8).join(", ")}</p>
            )}
            {result.error && <p className="mt-2 break-words text-destructive-deep">{result.error}</p>}
        </div>
    );
}

function useProviderTest(provider: AiProviderDescriptor) {
    return useMutation({
        mutationFn: () => testProvider(provider.key),
        onSuccess: (result) => {
            if (result.reachable) notify({ message: `${provider.label} is reachable.`, severity: "success" });
            else notify({ message: result.error ?? `${provider.label} is unreachable.`, severity: "error" });
        },
        onError: (error) =>
            notify({ message: getQueryErrorMessage(error, "Provider test failed."), severity: "error" }),
    });
}

function ProviderCard({ provider }: { provider: AiProviderDescriptor }) {
    const test = useProviderTest(provider);
    return (
        <SectionCard
            title={<span className="break-words">{provider.label}</span>}
            description={
                <span className="break-words">
                    {provider.default_model ? `Default model: ${provider.default_model}` : "No default model"}
                </span>
            }
            action={
                <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    disabled={test.isPending}
                    onClick={() => test.mutate()}
                >
                    {test.isPending ? <RefreshCw className="animate-spin" /> : <FlaskConical />}
                    Test connection
                </Button>
            }
        >
            <div className="flex flex-col gap-3">
                <ProviderBadges provider={provider} />
                {test.data && <ProviderTestResult result={test.data} />}
            </div>
        </SectionCard>
    );
}

export default function AiModelsPage() {
    const providers = useQuery({
        queryKey: queryKeys.ai.providers,
        queryFn: ({ signal }) => listProviders({ signal }),
        staleTime: QUERY_STALE_TIMES.aiProviders,
    });
    const items = providers.data ?? [];
    const generation = items.filter((provider) => provider.supports_generation).length;
    const embeddings = items.filter((provider) => provider.supports_embeddings).length;
    const available = items.filter((provider) => provider.available).length;

    return (
        <PageShell width="wide">
            <PageHeader
                title="Models"
                description="Inspect configured model providers and verify connectivity without leaving AI Studio."
            />
            <QueryBoundary
                isLoading={providers.isLoading}
                isError={providers.isError}
                error={providers.error}
                onRetry={() => void providers.refetch()}
                errorFallback="Failed to load model providers."
            >
                {items.length === 0 ? (
                    <p role="status" className="rounded-lg border border-border p-3 text-sm text-muted-foreground">
                        No model providers are configured for this deployment.
                    </p>
                ) : (
                    <div className="flex flex-col gap-4">
                        <MetricGrid columns={4}>
                            <StatCard label="Providers" value={items.length} icon={<Server />} />
                            <StatCard label="Available" value={available} icon={<CheckCircle2 />} color="success" />
                            <StatCard label="Generation" value={generation} icon={<Cpu />} color="secondary" />
                            <StatCard label="Embeddings" value={embeddings} icon={<Cpu />} color="info" />
                        </MetricGrid>
                        <div className="grid gap-3 lg:grid-cols-2">
                            {items.map((provider) => (
                                <ProviderCard key={provider.key} provider={provider} />
                            ))}
                        </div>
                    </div>
                )}
            </QueryBoundary>
        </PageShell>
    );
}
