import { useQuery } from "@tanstack/react-query";
import { Activity, CheckCircle2, Circle, ShieldCheck } from "lucide-react";
import { messagingApi, type MessagingHealth } from "@/api/messaging";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { SectionCard } from "@/components/Section";
import { queryKeys } from "@/lib/queryKeys";
import { useAuth } from "@/features/identity/useAuth";
import { AiReadiness } from "./AiReadiness";
import { MessagingChannels } from "./MessagingChannels";
import { MessagingDiagnostics } from "./MessagingDiagnostics";
import { MessagingHistory } from "./MessagingHistory";
import { errorText, safeCode } from "./messagingModel";

function HealthBadges({ health }: { health: MessagingHealth }) {
    const whatsappConfigured = health.providers?.some(
        (item) => item.provider === "whatsapp" && item.credential_status !== "unconfigured",
    );
    return (
        <div className="flex flex-wrap items-center gap-2">
            <Badge variant={health.enabled ? "success" : "outline"}>
                {health.enabled ? "Messaging enabled" : "Messaging disabled"}
            </Badge>
            <Badge variant={health.worker_healthy ? "success" : "warning"}>
                {health.worker_healthy ? "Worker healthy" : "Worker not reporting"}
            </Badge>
            <Badge variant="outline">{health.installations} installation(s)</Badge>
            <Badge variant={health.local_inference_ready ? "success" : "warning"}>
                Local inference: {health.local_inference_ready ? "ready" : "unavailable"}
            </Badge>
            <Badge variant={health.processing_policy_allowed ? "success" : "warning"}>
                External delivery: {health.processing_policy_allowed ? "allowed" : "blocked"}
            </Badge>
            {whatsappConfigured && !health.whatsapp_rollout_acknowledged && (
                <Badge variant="warning">WhatsApp rollout not acknowledged</Badge>
            )}
        </div>
    );
}

function ProviderStates({ providers }: { providers: MessagingHealth["providers"] }) {
    return providers?.map((provider) => (
        <p key={provider.provider} className="text-sm text-muted-foreground">
            {provider.provider === "telegram" ? "Telegram" : "WhatsApp"}: credentials{" "}
            {safeCode(provider.credential_status)}, webhook {safeCode(provider.webhook_status)},{" "}
            {provider.linked ? "linked" : "not linked"}
            {provider.window_open === false ? ", sending window closed" : ""}
        </p>
    ));
}

function SetupChecklist({ health }: { health: MessagingHealth }) {
    const providers = health.providers ?? [];
    const configured = providers.some((item) => item.credential_status !== "unconfigured");
    const webhook = providers.some((item) => ["configured", "observed"].includes(item.webhook_status));
    const linked = providers.some((item) => item.linked);
    const steps = [
        { done: configured, label: "Configure a provider installation" },
        { done: webhook, label: "Register or observe the provider webhook" },
        { done: health.local_inference_ready, label: "Publish a local assistant prompt and test inference" },
        { done: linked, label: "Pair your phone in the channel below" },
        { done: false, label: "Send a test message and check its delivery state" },
    ];
    return (
        <div className="grid gap-2">
            <h3 className="text-sm font-medium">Setup checklist</h3>
            <ol aria-label="Messaging setup checklist" className="grid gap-1 text-sm text-muted-foreground">
                {steps.map((step) => (
                    <li key={step.label} className="flex items-start gap-2">
                        {step.done ? (
                            <CheckCircle2 aria-hidden="true" className="mt-0.5 size-4 text-success" />
                        ) : (
                            <Circle aria-hidden="true" className="mt-0.5 size-4" />
                        )}
                        <span>{step.label}</span>
                    </li>
                ))}
            </ol>
        </div>
    );
}

function HealthDetails({ health }: { health: MessagingHealth }) {
    const lastProbe = (health.providers ?? [])
        .map((item) => item.last_checked_at)
        .filter((value): value is string => Boolean(value))
        .sort()
        .at(-1);
    return (
        <div className="grid gap-2">
            <HealthBadges health={health} />
            <SetupChecklist health={health} />
            {(health.oldest_queue_seconds ?? 0) > 0 && (
                <p className="text-sm text-muted-foreground">
                    Oldest queued message: {health.oldest_queue_seconds} seconds
                </p>
            )}
            <ProviderStates providers={health.providers} />
            {lastProbe && (
                <p className="text-xs text-muted-foreground">
                    Last credential probe: {new Date(lastProbe).toLocaleString()}
                </p>
            )}
            {Boolean(health.degraded_reasons?.length) && (
                <p className="text-sm text-muted-foreground">
                    Degraded: {health.degraded_reasons?.map(safeCode).join(", ")}
                </p>
            )}
        </div>
    );
}

function HealthSummary({ userId }: { userId: string }) {
    const health = useQuery({
        queryKey: queryKeys.messaging.health(userId),
        queryFn: ({ signal }) => messagingApi.health(signal),
        refetchInterval: 30_000,
        refetchIntervalInBackground: false,
    });
    if (health.isPending) return <p role="status">Checking messaging readiness…</p>;
    if (health.isError)
        return (
            <div role="alert" className="grid gap-2">
                <p>{errorText(health.error)}</p>
                <Button variant="outline" onClick={() => void health.refetch()}>
                    Retry readiness
                </Button>
            </div>
        );
    return <HealthDetails health={health.data} />;
}

export function MessagingSettings() {
    const { currentUser, isAdmin } = useAuth();
    if (!currentUser) return <p role="status">Sign in to manage messaging integrations.</p>;
    return (
        <section key={currentUser.id} aria-label="Messaging integrations" className="grid min-w-0 gap-4">
            <div className="grid gap-1">
                <h2 className="text-lg font-semibold">Messaging channels</h2>
                <p className="text-sm text-muted-foreground">
                    Connect your phone to the local text assistant and manage secure two-way messaging.
                </p>
            </div>
            <MessagingChannels userId={currentUser.id} isAdmin={isAdmin} />
            <SectionCard
                title={
                    <span className="flex items-center gap-2">
                        <Activity aria-hidden="true" /> Assistant readiness
                    </span>
                }
                description="Check the worker and local AI before sending messages."
            >
                <div className="grid gap-3">
                    <HealthSummary userId={currentUser.id} />
                    <AiReadiness userId={currentUser.id} />
                </div>
            </SectionCard>
            <MessagingHistory userId={currentUser.id} />
            {isAdmin && (
                <SectionCard
                    title={
                        <span className="flex items-center gap-2">
                            <ShieldCheck aria-hidden="true" /> Administration
                        </span>
                    }
                    description="Queue diagnostics. Use Configure on a channel to manage provider credentials."
                >
                    <MessagingDiagnostics userId={currentUser.id} />
                </SectionCard>
            )}
        </section>
    );
}
