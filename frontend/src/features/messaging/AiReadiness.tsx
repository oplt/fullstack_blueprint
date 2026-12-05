import { Button } from "@/components/ui/button";
import { useMutation, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { messagingApi } from "@/api/messaging";
import { queryKeys } from "@/lib/queryKeys";
import { safeCode } from "./messagingModel";

type ProbeResult = {
    reasonsKey: string;
    testedAt: string;
    succeeded: boolean;
    markerMatched: boolean;
};

function ProbeStatus({ result }: { result: ProbeResult }) {
    const message = result.succeeded
        ? result.markerMatched
            ? "Local inference succeeded in this session."
            : "The assistant replied without the exact bounded readiness marker."
        : "The assistant inference test failed in this session.";
    return (
        <p role="status">
            {message} Tested at {new Date(result.testedAt).toLocaleString()}. This result is session-only and is
            discarded when the configuration changes.
        </p>
    );
}

// The component coordinates query/probe states and derived display conditions.
// eslint-disable-next-line complexity
export function AiReadiness({ userId }: { userId: string }) {
    const readiness = useQuery({
        queryKey: queryKeys.messaging.readiness(userId),
        queryFn: ({ signal }) => messagingApi.readiness(signal),
        refetchInterval: 30_000,
        refetchIntervalInBackground: false,
    });
    const reasonsKey = (readiness.data ?? []).join("|");
    const [probeResult, setProbeResult] = useState<ProbeResult | null>(null);
    const probe = useMutation({
        mutationFn: messagingApi.testReadiness,
        onSuccess: (markerMatched) =>
            setProbeResult({
                reasonsKey,
                testedAt: new Date().toISOString(),
                succeeded: true,
                markerMatched,
            }),
        onError: () =>
            setProbeResult({
                reasonsKey,
                testedAt: new Date().toISOString(),
                succeeded: false,
                markerMatched: false,
            }),
    });
    if (readiness.isPending) return <p role="status">Checking assistant configuration…</p>;
    if (readiness.isError)
        return (
            <div role="alert" className="grid gap-2">
                <p>Assistant configuration could not be checked.</p>
                <Button variant="outline" onClick={() => void readiness.refetch()}>
                    Retry assistant check
                </Button>
            </div>
        );
    const configured = readiness.data.length === 0;
    const currentResult = probeResult?.reasonsKey === reasonsKey ? probeResult : null;
    return (
        <div className="grid gap-2">
            <p>
                {configured
                    ? "Assistant configured"
                    : `Assistant configuration required: ${readiness.data.map(safeCode).join(", ")}`}
            </p>
            <p className="text-sm text-muted-foreground">
                Publish and activate your own text prompt with key messaging, provider openai_compatible, and{" "}
                {"{{ user_message }}"} in the user prompt only. Configure a trusted local inference endpoint on the
                server. Configuration alone does not prove the model is reachable.
            </p>
            <Button variant="outline" disabled={probe.isPending || !configured} onClick={() => probe.mutate()}>
                {probe.isPending ? "Testing from API…" : "Test assistant from API"}
            </Button>
            {currentResult && <ProbeStatus result={currentResult} />}
            {probeResult && !currentResult && (
                <p role="status">The previous test result belongs to an older configuration. Run the test again.</p>
            )}
            <p className="text-xs text-muted-foreground">
                This explicit test runs from the API process and never sends a phone message. Worker liveness and
                provider readiness are reported separately above. Expected probe output is exactly “Ready” or “The
                assistant is ready” with optional final punctuation.
            </p>
            <p className="text-xs text-muted-foreground">
                Text only. Templates, memory, RAG, application commands, writes, and voice are unavailable.
            </p>
        </div>
    );
}
