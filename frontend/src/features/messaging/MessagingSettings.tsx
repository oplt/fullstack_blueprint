import { MessagingDiagnostics } from "./MessagingDiagnostics";
import { AiReadiness } from "./AiReadiness";
import { useQuery } from "@tanstack/react-query";
import { MessageCircle, ShieldCheck } from "lucide-react";

import { messagingApi } from "@/api/messaging";
import { Badge } from "@/components/ui/badge";
import { SectionCard } from "@/components/Section";
import { queryKeys } from "@/lib/queryKeys";
import { useAuth } from "@/features/identity/useAuth";

import { MessagingChannels } from "./MessagingChannels";
import { MessagingHistory } from "./MessagingHistory";
import { MessagingInstallations } from "./MessagingInstallations";
import { errorText, safeCode } from "./messagingModel";

function HealthSummary({ userId }: { userId: string }) {
    const health = useQuery({
        queryKey: [...queryKeys.messaging.health, userId],
        queryFn: ({ signal }) => messagingApi.health(signal),
        refetchInterval: 30_000,
    });
    if (health.isPending) return <p role="status">Checking messaging readiness…</p>;
    if (health.isError) {
        return (
            <p role="alert" className="ds-muted-copy">
                Messaging readiness could not be loaded: {errorText(health.error)}
            </p>
        );
    }
    return (
        <div className="grid gap-ui-sm">
            <div className="flex flex-wrap items-center gap-ui-xs">
                <Badge variant={health.data.enabled ? "success" : "outline"}>
                    {health.data.enabled ? "Enabled" : "Disabled"}
                </Badge>
                <Badge variant={health.data.worker_healthy ? "success" : "warning"}>
                    Worker {health.data.worker_healthy ? "healthy" : "not reporting"}
                </Badge>
                <Badge variant="outline">{health.data.installations} installation(s)</Badge>
            </div>
            {(health.data.degraded_reasons ?? []).length > 0 && (
                <p className="ds-muted-copy">
                    Degraded: {(health.data.degraded_reasons ?? []).map(safeCode).join(", ")}
                </p>
            )}
            <p className="ds-muted-caption">Scope: {userId.slice(0, 8)}…</p>
        </div>
    );
}

export function MessagingSettings() {
    const { currentUser, isAdmin } = useAuth();
    if (!currentUser) {
        return <p role="status">Sign in to manage messaging integrations.</p>;
    }
    return (
        <section key={currentUser.id} aria-label="Messaging integrations" className="grid gap-ui-md">
            <SectionCard
                title={
                    <span className="flex items-center gap-ui-sm">
                        <MessageCircle /> Messaging bridges
                    </span>
                }
                description="Link a phone to the workspace assistant, manage provider installations and review activity."
            >
                <HealthSummary userId={currentUser.id} />
                <AiReadiness userId={currentUser.id} />
            </SectionCard>
            {isAdmin && (
                <SectionCard
                    title={
                        <span className="flex items-center gap-ui-sm">
                            <ShieldCheck /> Administration
                        </span>
                    }
                    description="Provider credentials are encrypted, write-only and scoped to this deployment."
                >
                    <MessagingInstallations key={currentUser.id} />
                    <MessagingDiagnostics key={`diagnostics-${currentUser.id}`} userId={currentUser.id} />
                </SectionCard>
            )}
            <MessagingChannels key={currentUser.id} userId={currentUser.id} />
            <MessagingHistory key={currentUser.id} userId={currentUser.id} />
        </section>
    );
}
