import { Button } from "@/components/ui/button";
import { useMutation, useQuery } from "@tanstack/react-query";
import { messagingApi } from "@/api/messaging";
import { queryKeys } from "@/lib/queryKeys";
import { safeCode } from "./messagingModel";

export function AiReadiness({ userId }: { userId: string }) {
    const probe = useMutation({ mutationFn: messagingApi.testReadiness });
    const readiness = useQuery({
        queryKey: queryKeys.messaging.readiness(userId),
        queryFn: ({ signal }) => messagingApi.readiness(signal),
        refetchInterval: 30_000,
        refetchIntervalInBackground: false,
    });
    if (readiness.isPending) return <p role="status">Checking assistant readiness…</p>;
    if (readiness.isError) return <p role="alert">Assistant readiness could not be checked.</p>;
    return (
        <div className="grid gap-2">
            <p>
                {readiness.data.length
                    ? `Assistant setup required: ${readiness.data.map(safeCode).join(", ")}`
                    : "Assistant ready"}
            </p>
            <p className="text-sm text-muted-foreground">
                Publish and activate your own text prompt with key messaging, provider openai_compatible, and{" "}
                {"{{ user_message }}"} in the user prompt only. Configure a trusted local inference endpoint on the
                server.
            </p>
            <Button
                variant="outline"
                disabled={probe.isPending || readiness.data.length > 0}
                onClick={() => probe.mutate()}
            >
                Test local assistant
            </Button>
            {probe.isSuccess && (
                <p role="status">
                    {probe.data ? "Local inference succeeded." : "The assistant replied without the expected bounded readiness marker."}
                </p>
            )}
            {probe.isError && <p role="alert">Assistant test failed. Check local inference setup.</p>}
            <p className="text-xs text-muted-foreground">
                Text only. Templates, memory, RAG, application commands, writes, and voice are unavailable.
            </p>
        </div>
    );
}
