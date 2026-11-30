import { Button } from "@/components/ui/button";
import { FormField } from "@/components/ui/form-field";
import { Badge } from "@/components/ui/badge";
import { Switch } from "@/components/ui/switch";
import { Zap, Flag, KeyRound, Link, Webhook } from "lucide-react";
import { EmptyState } from "../../components/Feedback";
import { FormGrid } from "../../components/ui/FormGrid";
import { ActionBar, Stack } from "../../components/PageLayout";
import { QueryErrorAlert } from "../../components/ui/QueryBoundary";
import { ResponsiveCardGrid } from "../../components/Section";
import { SectionCard } from "../../components/Section";
import { Skeleton } from "../../components/ui/skeleton";
import { formatCurrency, formatDateTime } from "@/lib/formatters";
import type { PlatformModel } from "./usePlatformView";

export function BillingSection({ m }: { m: PlatformModel }) {
    const plans = m.plansQuery.data;
    const subscription = m.subscriptionQuery.data;
    return (
        <SectionCard title="Billing" description="Review plans and switch when your usage changes.">
            {(m.subscriptionQuery.isError || m.plansQuery.isError) && (
                <QueryErrorAlert
                    error={m.subscriptionQuery.error ?? m.plansQuery.error}
                    fallback="Failed to load billing data."
                    onRetry={() => {
                        void m.subscriptionQuery.refetch();
                        void m.plansQuery.refetch();
                    }}
                />
            )}
            {m.subscriptionQuery.isLoading || m.plansQuery.isLoading ? (
                <ResponsiveCardGrid columns={3}>
                    {Array.from({ length: 3 }).map((_, i) => (
                        <Skeleton key={i} className="h-48 w-full" />
                    ))}
                </ResponsiveCardGrid>
            ) : (
                <Stack gap="md">
                    <div role="alert" className="rounded-lg border border-border p-3 text-sm/5">
                        Current plan: {subscription?.plan.name ?? "No plan selected"}
                    </div>
                    {!plans?.length ? (
                        <EmptyState
                            icon={<Zap />}
                            title="No subscription plans yet"
                            description="Plans will appear here once billing is configured for your workspace."
                        />
                    ) : (
                        <ResponsiveCardGrid columns={3}>
                            {plans.map((plan) => {
                                const current = subscription?.plan.code === plan.code;
                                return (
                                    <div
                                        key={plan.id}
                                        className="flex min-w-0 flex-col gap-2 rounded-md border border-border bg-card p-4 text-sm text-card-foreground data-[selected=true]:bg-primary/10"
                                        data-selected={current}
                                    >
                                        <div className="flex min-w-0 flex-wrap items-start justify-between gap-2">
                                            <div className="min-w-0">
                                                <h6 className="break-words">{plan.name}</h6>
                                                <p className="break-words text-muted-foreground">
                                                    {plan.description || "Subscription plan"}
                                                </p>
                                            </div>
                                            <p className="shrink-0 text-sm/5 font-medium">
                                                {formatCurrency(plan.price_cents)}/{plan.interval}
                                            </p>
                                        </div>
                                        <div className="flex flex-row flex-wrap gap-2">
                                            {plan.features.map((feature) => (
                                                <Badge key={feature} variant="outline">
                                                    {feature}
                                                </Badge>
                                            ))}
                                        </div>
                                        <Button
                                            variant={current ? "outline" : "default"}
                                            disabled={m.selectPlanMutation.isPending || current}
                                            onClick={() => m.selectPlanMutation.mutate(plan.code)}
                                            type="button"
                                            className="mt-auto self-start"
                                        >
                                            {current ? "Current plan" : "Switch plan"}
                                        </Button>
                                    </div>
                                );
                            })}
                        </ResponsiveCardGrid>
                    )}
                </Stack>
            )}
        </SectionCard>
    );
}

export function ApiKeysSection({ m }: { m: PlatformModel }) {
    const q = m.apiKeysQuery;
    return (
        <SectionCard title="API keys" description="Create and revoke developer credentials with cleaner visibility.">
            <Stack gap="md">
                {q.isError && (
                    <QueryErrorAlert
                        error={q.error}
                        fallback="Failed to load API keys."
                        onRetry={() => void q.refetch()}
                    />
                )}
                {m.revealedKey && (
                    <div role="alert" className="rounded-lg border border-border p-3 text-sm/5">
                        New key: <span className="break-all font-mono text-sm/5">{m.revealedKey}</span>. Copy it now. It
                        will not be shown again.
                    </div>
                )}
                <FormGrid columns="2">
                    <FormField
                        label="Key name"
                        value={m.apiKeyName}
                        onChange={(e: any) => {
                            m.setApiKeyName(e.target.value);
                            m.setApiKeyNameError(null);
                        }}
                        error={Boolean(m.apiKeyNameError)}
                        description={m.apiKeyNameError ?? "At least 2 characters. Shown in your key list only."}
                    />
                </FormGrid>
                <ActionBar align="start">
                    <Button
                        disabled={m.createApiKeyMutation.isPending || m.apiKeyName.trim().length < 2}
                        onClick={() => {
                            const name = m.apiKeyName.trim();
                            if (name.length < 2) m.setApiKeyNameError("Key name must be at least 2 characters.");
                            else m.createApiKeyMutation.mutate(name);
                        }}
                        type="button"
                    >
                        {m.createApiKeyMutation.isPending ? "Creating..." : "Create key"}
                    </Button>
                </ActionBar>
                {q.isLoading ? (
                    <Skeleton className="h-24 w-full" />
                ) : q.data?.length ? (
                    <div className="flex flex-col gap-2">
                        {q.data.map((key) => (
                            <div
                                key={key.id}
                                className="flex min-w-0 flex-col gap-2 rounded-md border border-border bg-card p-4 text-sm text-card-foreground"
                            >
                                <div className="flex min-w-0 flex-wrap items-start justify-between gap-3">
                                    <div className="min-w-0">
                                        <p className="break-words font-medium">{key.name}</p>
                                        <p className="break-all text-muted-foreground">Prefix {key.key_prefix}</p>
                                        <span className="text-muted-foreground">
                                            Created {formatDateTime(key.created_at)}
                                            {key.last_used_at ? ` • Last used ${formatDateTime(key.last_used_at)}` : ""}
                                        </span>
                                    </div>
                                    <Button
                                        disabled={Boolean(key.revoked_at) || m.revokeApiKeyMutation.isPending}
                                        onClick={() => m.revokeApiKeyMutation.mutate(key.id)}
                                        type="button"
                                    >
                                        {key.revoked_at ? "Revoked" : "Revoke"}
                                    </Button>
                                </div>
                            </div>
                        ))}
                    </div>
                ) : (
                    <EmptyState
                        icon={<KeyRound />}
                        title="No API keys yet"
                        description="Create a key when you are ready to integrate external systems or automation."
                    />
                )}
            </Stack>
        </SectionCard>
    );
}

export function WebhooksSection({ m }: { m: PlatformModel }) {
    const q = m.webhooksQuery;
    const d = m.webhookDraft;
    return (
        <SectionCard title="Webhooks" description="Configure delivery endpoints for outbound platform events.">
            <Stack gap="md">
                {q.isError && (
                    <QueryErrorAlert
                        error={q.error}
                        fallback="Failed to load webhooks."
                        onRetry={() => void q.refetch()}
                    />
                )}
                {m.revealedWebhookSecret && (
                    <div role="alert" className="rounded-lg border border-border p-3 text-sm/5">
                        New webhook signing secret: <strong className="break-all">{m.revealedWebhookSecret}</strong>
                    </div>
                )}
                {m.lastWebhookResult && (
                    <div role="alert" className="rounded-lg border border-border p-3 text-sm/5">
                        {m.lastWebhookResult}
                    </div>
                )}
                <FormGrid columns="2">
                    <FormField
                        label="Target URL"
                        value={d.target_url}
                        onChange={(e: any) => {
                            m.setWebhookUrlError(null);
                            m.setWebhookDraft((v) => ({ ...v, target_url: e.target.value }));
                        }}
                        error={Boolean(m.webhookUrlError)}
                        description={m.webhookUrlError ?? "Must be a valid http(s) URL"}
                    />
                    <FormField
                        label="Description"
                        value={d.description}
                        onChange={(e: any) => m.setWebhookDraft((v) => ({ ...v, description: e.target.value }))}
                    />
                    <FormField
                        label="Events"
                        value={d.events}
                        onChange={(e: any) => m.setWebhookDraft((v) => ({ ...v, events: e.target.value }))}
                        description="Comma-separated event names"
                    />
                </FormGrid>
                <ActionBar align="start">
                    <Button
                        disabled={m.createWebhookMutation.isPending || d.target_url.trim().length < 8}
                        onClick={m.submitWebhook}
                        type="button"
                    >
                        {m.createWebhookMutation.isPending ? "Creating..." : "Create webhook"}
                    </Button>
                </ActionBar>
                {q.isLoading ? (
                    <Skeleton className="h-36 w-full" />
                ) : q.data?.length ? (
                    <div className="flex flex-col gap-2">
                        {q.data.map((webhook) => (
                            <div
                                key={webhook.id}
                                className="flex min-w-0 flex-col gap-2 rounded-md border border-border bg-card p-4 text-sm text-card-foreground"
                            >
                                <div className="flex min-w-0 flex-wrap items-start justify-between gap-3">
                                    <div className="min-w-0">
                                        <p className="break-all font-medium">{webhook.target_url}</p>
                                        {webhook.description && (
                                            <p className="break-words text-muted-foreground">{webhook.description}</p>
                                        )}
                                    </div>
                                    <Switch
                                        aria-label={`Activate webhook ${webhook.target_url}`}
                                        checked={webhook.is_active}
                                        disabled={m.toggleWebhookMutation.isPending}
                                        onCheckedChange={(checked) =>
                                            m.toggleWebhookMutation.mutate({
                                                id: webhook.id,
                                                is_active: checked,
                                            })
                                        }
                                    />
                                </div>
                                <div className="flex flex-row flex-wrap gap-2">
                                    {webhook.events.map((event) => (
                                        <Badge key={event} variant="outline">
                                            {event}
                                        </Badge>
                                    ))}
                                </div>
                                <span className="text-muted-foreground">
                                    {webhook.last_tested_at
                                        ? `Last tested ${formatDateTime(webhook.last_tested_at)}`
                                        : "Not tested yet"}
                                </span>
                                <ActionBar align="start">
                                    <Button onClick={() => m.testWebhookMutation.mutate(webhook.id)} type="button">
                                        <Link />
                                        Test delivery
                                    </Button>
                                    <Button onClick={() => m.deleteWebhookMutation.mutate(webhook.id)} type="button">
                                        Delete
                                    </Button>
                                </ActionBar>
                            </div>
                        ))}
                    </div>
                ) : (
                    <EmptyState
                        icon={<Webhook />}
                        title="No webhooks configured"
                        description="Create an endpoint to push platform events into your own systems."
                    />
                )}
            </Stack>
        </SectionCard>
    );
}

export function FlagsSection({ m }: { m: PlatformModel }) {
    const q = m.flagsQuery;
    return (
        <SectionCard
            title="Feature flags"
            description="These flags are active for your account based on current platform configuration."
        >
            {q.isError && (
                <QueryErrorAlert
                    error={q.error}
                    fallback="Failed to load feature flags."
                    onRetry={() => void q.refetch()}
                />
            )}
            {q.isLoading ? (
                <Skeleton className="h-36" />
            ) : q.data?.length ? (
                <ResponsiveCardGrid columns={3}>
                    {q.data.map((flag) => (
                        <div
                            key={flag.id}
                            className="flex min-w-0 flex-col gap-2 rounded-md border border-border bg-card p-4 text-sm text-card-foreground"
                        >
                            <div className="flex min-w-0 flex-wrap items-start justify-between gap-2">
                                <div className="min-w-0">
                                    <p className="break-words font-medium">{flag.name}</p>
                                    <p className="break-all text-muted-foreground">{flag.key}</p>
                                </div>
                                <Badge variant={flag.is_enabled ? "success" : "secondary"}>
                                    {flag.is_enabled ? "Enabled" : "Disabled"}
                                </Badge>
                            </div>
                            {flag.description && (
                                <p className="break-words text-muted-foreground">{flag.description}</p>
                            )}
                        </div>
                    ))}
                </ResponsiveCardGrid>
            ) : (
                <EmptyState
                    icon={<Flag />}
                    title="No feature flags configured"
                    description="Flags will appear here when the platform exposes rollout-based capabilities."
                />
            )}
        </SectionCard>
    );
}
