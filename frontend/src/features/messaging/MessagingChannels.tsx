import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link2, MessageCircle, RefreshCcw, Send, Settings2, Unlink } from "lucide-react";
import { useCallback, useEffect, useRef, useState, type MutableRefObject } from "react";
import { messagingApi, type Channel, type MessagingHealth, type Pair, type Provider } from "@/api/messaging";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import {
    Dialog,
    DialogContent,
    DialogDescription,
    DialogHeader,
    DialogTitle,
    DialogTrigger,
} from "@/components/ui/dialog";
import { Textarea } from "@/components/ui/textarea";
import { ResponsiveCardGrid } from "@/components/Section";
import { queryKeys } from "@/lib/queryKeys";
import { MessagingInstallations } from "./MessagingInstallations";
import { PairingPanel } from "./PairingPanel";
import { errorText, PROVIDER_LABELS, safeCode } from "./messagingModel";

const PROVIDERS: Provider[] = ["telegram", "whatsapp"];
const DESCRIPTIONS: Record<Provider, string> = {
    telegram: "Private chat with your Telegram bot.",
    whatsapp: "Two-way messaging through WhatsApp Business.",
};

type Status = { label: string; tone: "outline" | "warning" | "success" };

function availabilityStatus(channel: Channel): Status | null {
    if (channel.link_status === "provider_disabled") return { label: "Provider disabled", tone: "outline" };
    if (channel.link_status === "requires_repair") return { label: "Re-link required", tone: "warning" };
    if (channel.delivery_allowed === false) return { label: "Policy blocked", tone: "warning" };
    if (!channel.configured) return { label: "Not configured", tone: "outline" };
    return null;
}

function needsProviderRepair(channel: Channel, health?: MessagingHealth): boolean {
    if (channel.installation_id) {
        return (
            channel.installation_health === "unhealthy" ||
            channel.installation_webhook_status === "mismatch" ||
            channel.installation_webhook_stale === true ||
            channel.installation_operation_status === "needs_reconciliation"
        );
    }
    // Environment-managed singleton: only provider-wide health is available.
    const state = health?.providers?.find((item) => item.provider === channel.provider);
    return state?.credential_status === "unhealthy" || state?.webhook_status === "mismatch";
}

function connectionStatus(channel: Channel, health?: MessagingHealth): Status {
    if (needsProviderRepair(channel, health)) return { label: "Needs repair", tone: "warning" };
    if (!channel.linked) return { label: "Not linked", tone: "outline" };
    if (channel.window_open === false) return { label: "Window closed", tone: "warning" };
    return { label: "Linked", tone: health?.worker_healthy === false ? "warning" : "success" };
}

function ChannelStatus({ channel, health }: { channel?: Channel; health?: MessagingHealth }) {
    if (!channel) return <Badge variant="outline">Unavailable</Badge>;
    const status = availabilityStatus(channel) ?? connectionStatus(channel, health);
    return <Badge variant={status.tone}>{status.label}</Badge>;
}

type ProviderHealth = NonNullable<MessagingHealth["providers"]>[number];

function credentialTone(status: string): Status["tone"] {
    if (status === "healthy") return "success";
    if (status === "unhealthy") return "warning";
    return "outline";
}

function ProviderHealthBadges({
    provider,
    health,
    state,
}: {
    provider: Provider;
    health: MessagingHealth;
    state?: ProviderHealth;
}) {
    const credentials = state?.credential_status ?? "unknown";
    const webhook = state?.webhook_status ?? "unknown";
    return (
        <div className="flex flex-wrap gap-2" aria-label={`${PROVIDER_LABELS[provider]} service status`}>
            <Badge variant={credentialTone(credentials)}>Credentials: {safeCode(credentials)}</Badge>
            <Badge variant={webhook === "mismatch" ? "warning" : "outline"}>Webhook: {safeCode(webhook)}</Badge>
            {!health.worker_healthy && <Badge variant="warning">Worker unavailable</Badge>}
            {!health.enabled && <Badge variant="warning">Messaging disabled</Badge>}
            {health.processing_policy_allowed === false && <Badge variant="warning">Policy blocked</Badge>}
        </div>
    );
}

function ChannelHealth({
    provider,
    health,
    loading,
    failed,
}: {
    provider: Provider;
    health?: MessagingHealth;
    loading: boolean;
    failed: boolean;
}) {
    if (loading)
        return (
            <p role="status" className="text-xs text-muted-foreground">
                Checking provider health…
            </p>
        );
    if (failed || !health)
        return (
            <p role="status" className="text-xs text-muted-foreground">
                Provider health unavailable.
            </p>
        );
    const state: ProviderHealth | undefined = health.providers?.find((item) => item.provider === provider);
    return <ProviderHealthBadges provider={provider} health={health} state={state} />;
}

function useRefreshMessaging(userId: string) {
    const client = useQueryClient();
    return useCallback(async () => {
        await Promise.all([
            client.invalidateQueries({ queryKey: queryKeys.messaging.channels(userId) }),
            client.invalidateQueries({ queryKey: queryKeys.messaging.messages(userId) }),
            client.invalidateQueries({ queryKey: queryKeys.messaging.health(userId) }),
            client.invalidateQueries({ queryKey: queryKeys.messaging.readiness(userId) }),
        ]);
    }, [client, userId]);
}

type SendAttempt = { userId: string; provider: Provider; bindingId: string; text: string; id: string };

function sendAllowed(channel: Channel): boolean {
    return (
        !!channel.binding_id &&
        channel.configured &&
        channel.linked &&
        channel.window_open !== false &&
        channel.delivery_allowed !== false
    );
}

function getSendAttempt(
    attemptRef: MutableRefObject<SendAttempt | null>,
    userId: string,
    provider: Provider,
    bindingId: string,
    text: string,
): SendAttempt {
    const previous = attemptRef.current;
    if (
        previous?.text === text &&
        previous.userId === userId &&
        previous.provider === provider &&
        previous.bindingId === bindingId
    )
        return previous;
    const next = { userId, provider, bindingId, text, id: crypto.randomUUID() };
    attemptRef.current = next;
    return next;
}

function SendForm({
    channel,
    userId,
    attemptRef,
}: {
    channel: Channel;
    userId: string;
    attemptRef: MutableRefObject<SendAttempt | null>;
}) {
    const [text, setText] = useState("");
    const refresh = useRefreshMessaging(userId);
    useEffect(() => {
        const previous = attemptRef.current;
        if (
            previous &&
            (previous.userId !== userId ||
                previous.provider !== channel.provider ||
                previous.bindingId !== channel.binding_id)
        )
            attemptRef.current = null;
    }, [attemptRef, userId, channel.provider, channel.binding_id]);
    const send = useMutation({
        mutationFn: (attempt: SendAttempt) =>
            messagingApi.send({
                provider: attempt.provider,
                text: attempt.text,
                request_id: attempt.id,
                binding_id: attempt.bindingId,
            }),
        onSuccess: async (_job, attempt) => {
            setText("");
            if (attemptRef.current?.id === attempt.id) attemptRef.current = null;
            await refresh();
        },
    });
    const allowed = sendAllowed(channel);
    function submit() {
        const value = text.trim();
        if (!allowed || !channel.binding_id || !value || send.isPending) return;
        send.mutate(getSendAttempt(attemptRef, userId, channel.provider, channel.binding_id, value));
    }
    return (
        <form
            className="grid gap-3"
            onSubmit={(event) => {
                event.preventDefault();
                submit();
            }}
        >
            <label htmlFor={`message-${channel.provider}`} className="text-sm font-medium">
                Message to {channel.address_hint ?? PROVIDER_LABELS[channel.provider]}
            </label>
            <Textarea
                id={`message-${channel.provider}`}
                value={text}
                maxLength={1800}
                disabled={send.isPending || !allowed}
                onChange={(event) => {
                    setText(event.target.value);
                    if (send.isSuccess) send.reset();
                }}
            />
            <p className="text-xs text-muted-foreground">
                {text.length}/1800 characters. Messages are queued, not sent immediately.
            </p>
            <Button type="submit" disabled={!allowed || !text.trim() || send.isPending}>
                <Send aria-hidden="true" /> {send.isPending ? "Queuing…" : "Send message"}
            </Button>
            {send.isSuccess && <p role="status">Message queued.</p>}
            {send.isError && <p role="alert">{errorText(send.error)}</p>}
        </form>
    );
}

function Disconnect({ channel, userId }: { channel: Channel; userId: string }) {
    const [confirm, setConfirm] = useState(false);
    const refresh = useRefreshMessaging(userId);
    const disconnect = useMutation({ mutationFn: () => messagingApi.disconnect(channel.provider), onSuccess: refresh });
    if (!confirm)
        return (
            <Button type="button" variant="outline" onClick={() => setConfirm(true)}>
                <Unlink aria-hidden="true" /> Disconnect
            </Button>
        );
    return (
        <div className="grid gap-2 border-t border-border pt-3">
            <p>Disconnecting cancels queued work. In-flight delivery may already have reached the provider.</p>
            <div className="flex flex-wrap gap-2">
                <Button
                    type="button"
                    variant="destructive"
                    disabled={disconnect.isPending}
                    onClick={() => disconnect.mutate()}
                >
                    Confirm disconnect
                </Button>
                <Button type="button" variant="ghost" disabled={disconnect.isPending} onClick={() => setConfirm(false)}>
                    Cancel
                </Button>
            </div>
            {disconnect.isError && <p role="alert">{errorText(disconnect.error)}</p>}
        </div>
    );
}

function ChannelDetails({
    channel,
    userId,
    attemptRef,
}: {
    channel: Channel;
    userId: string;
    attemptRef: MutableRefObject<SendAttempt | null>;
}) {
    const [pair, setPair] = useState<Pair | null>(null);
    const refresh = useRefreshMessaging(userId);
    return (
        <div className="grid gap-4">
            {channel.delivery_allowed === false && (
                <p role="status">External delivery is blocked by the active processing policy.</p>
            )}
            {channel.window_open === false && channel.linked && (
                <p role="status">
                    Send a message to the WhatsApp business number first to reopen the customer service window.
                </p>
            )}
            {channel.linked ? (
                <>
                    <SendForm
                        key={`${userId}:${channel.binding_id ?? "unlinked"}`}
                        channel={channel}
                        userId={userId}
                        attemptRef={attemptRef}
                    />
                    <Disconnect channel={channel} userId={userId} />
                </>
            ) : channel.configured ? (
                <PairingPanel channel={channel} userId={userId} pair={pair} onPair={setPair} onDone={refresh} />
            ) : (
                <p role="status">Ask an administrator to configure this provider.</p>
            )}
        </div>
    );
}

function ChannelHeading({
    provider,
    channel,
    health,
    loading,
}: {
    provider: Provider;
    channel?: Channel;
    health?: MessagingHealth;
    loading: boolean;
}) {
    const Icon = provider === "telegram" ? Send : MessageCircle;
    return (
        <div className="flex min-w-0 items-start gap-3">
            <span className="flex size-10 shrink-0 items-center justify-center rounded-lg border border-border bg-muted">
                <Icon aria-hidden="true" />
            </span>
            <div className="grid min-w-0 flex-1 gap-1">
                <CardTitle as="h3">{PROVIDER_LABELS[provider]}</CardTitle>
                <CardDescription>{DESCRIPTIONS[provider]}</CardDescription>
            </div>
            {loading ? <Badge variant="outline">Checking</Badge> : <ChannelStatus channel={channel} health={health} />}
        </div>
    );
}

function ChannelFacts({ channel }: { channel?: Channel }) {
    const inbound =
        channel?.linked && channel.last_inbound_at ? new Date(channel.last_inbound_at).toLocaleString() : "—";
    return (
        <dl className="grid gap-2 text-sm">
            <div className="flex flex-wrap justify-between gap-2">
                <dt className="text-muted-foreground">Linked account</dt>
                <dd>{channel?.linked ? (channel.address_hint ?? "Linked") : "None"}</dd>
            </div>
            <div className="flex flex-wrap justify-between gap-2">
                <dt className="text-muted-foreground">Provider account</dt>
                <dd className="break-all">{channel?.installation_hint ?? "—"}</dd>
            </div>
            <div className="flex flex-wrap justify-between gap-2">
                <dt className="text-muted-foreground">Last incoming</dt>
                <dd>{inbound}</dd>
            </div>
        </dl>
    );
}

function ChannelLinkAction({
    channel,
    userId,
    attemptRef,
}: {
    channel?: Channel;
    userId: string;
    attemptRef: MutableRefObject<SendAttempt | null>;
}) {
    if (!channel || (!channel.configured && !channel.linked)) return null;
    const label = PROVIDER_LABELS[channel.provider];
    const action = channel.linked ? "Manage" : "Link";
    const disabled = !channel.linked && channel.delivery_allowed === false;
    return (
        <Dialog>
            <DialogTrigger
                render={
                    <Button type="button" variant="default" aria-label={`${action} ${label}`} disabled={disabled} />
                }
            >
                {channel.linked ? <MessageCircle aria-hidden="true" /> : <Link2 aria-hidden="true" />}
                {channel.linked ? "Manage" : "Link phone"}
            </DialogTrigger>
            <DialogContent className="max-w-lg">
                <DialogHeader>
                    <DialogTitle>{label} account</DialogTitle>
                    <DialogDescription>Pair, send messages or disconnect your linked account.</DialogDescription>
                </DialogHeader>
                <ChannelDetails channel={channel} userId={userId} attemptRef={attemptRef} />
            </DialogContent>
        </Dialog>
    );
}

function ChannelConfigureAction({ provider, userId }: { provider: Provider; userId: string }) {
    const label = PROVIDER_LABELS[provider];
    const [open, setOpen] = useState(false);
    const [busy, setBusy] = useState(false);
    return (
        <Dialog
            open={open}
            onOpenChange={(next) => {
                // Never close the credential dialog while a save/revoke is in flight.
                if (busy && !next) return;
                setOpen(next);
            }}
        >
            <DialogTrigger render={<Button type="button" variant="outline" aria-label={`Configure ${label}`} />}>
                <Settings2 aria-hidden="true" /> Configure
            </DialogTrigger>
            <DialogContent className="max-w-lg" showCloseButton={!busy}>
                <DialogHeader>
                    <DialogTitle>Configure {label}</DialogTitle>
                    <DialogDescription>
                        Manage provider credentials and callback settings. Credentials stay on the server and are never
                        cached in the browser.
                    </DialogDescription>
                </DialogHeader>
                {busy && (
                    <p role="status" className="text-sm text-muted-foreground">
                        A credential operation is in progress. This dialog cannot be closed until it finishes.
                    </p>
                )}
                <MessagingInstallations provider={provider} userId={userId} onBusyChange={setBusy} />
            </DialogContent>
        </Dialog>
    );
}

function ChannelActions({
    provider,
    channel,
    userId,
    isAdmin,
    attemptRef,
}: {
    provider: Provider;
    channel?: Channel;
    userId: string;
    isAdmin: boolean;
    attemptRef: MutableRefObject<SendAttempt | null>;
}) {
    return (
        <div className="grid gap-3">
            {channel?.window_open === false && channel.linked && (
                <p className="text-xs text-muted-foreground">
                    WhatsApp free-form sending is unavailable until the phone messages the business.
                </p>
            )}
            <div className="flex flex-wrap gap-2">
                <ChannelLinkAction channel={channel} userId={userId} attemptRef={attemptRef} />
                {isAdmin && <ChannelConfigureAction provider={provider} userId={userId} />}
                {!isAdmin && !channel?.configured && !channel?.linked && (
                    <p className="text-sm text-muted-foreground">Administrator setup required.</p>
                )}
            </div>
        </div>
    );
}

function ChannelCard({
    provider,
    channel,
    userId,
    isAdmin,
    health,
    healthLoading,
    healthFailed,
    channelLoading,
}: {
    provider: Provider;
    channel?: Channel;
    userId: string;
    isAdmin: boolean;
    health?: MessagingHealth;
    healthLoading: boolean;
    healthFailed: boolean;
    channelLoading: boolean;
}) {
    const attemptRef = useRef<SendAttempt | null>(null);
    return (
        <Card as="article" className="min-w-0">
            <CardHeader>
                <ChannelHeading provider={provider} channel={channel} health={health} loading={channelLoading} />
            </CardHeader>
            <CardContent className="grid gap-3">
                <ChannelFacts channel={channel} />
                <ChannelHealth provider={provider} health={health} loading={healthLoading} failed={healthFailed} />
                <ChannelActions
                    provider={provider}
                    channel={channel}
                    userId={userId}
                    isAdmin={isAdmin}
                    attemptRef={attemptRef}
                />
            </CardContent>
        </Card>
    );
}

export function MessagingChannels({ userId, isAdmin = false }: { userId: string; isAdmin?: boolean }) {
    const channels = useQuery({
        queryKey: queryKeys.messaging.channels(userId),
        queryFn: ({ signal }) => messagingApi.channels(signal),
        refetchInterval: 15_000,
        refetchIntervalInBackground: false,
    });
    const health = useQuery({
        queryKey: queryKeys.messaging.health(userId),
        queryFn: ({ signal }) => messagingApi.health(signal),
        refetchInterval: 30_000,
        refetchIntervalInBackground: false,
    });
    return (
        <div className="grid gap-3">
            {channels.isPending && <p role="status">Loading messaging channels…</p>}
            {channels.isError && (
                <div role="alert" className="grid gap-2">
                    <p>{errorText(channels.error)}</p>
                    <Button onClick={() => void channels.refetch()}>Retry</Button>
                </div>
            )}
            <div className="flex justify-end">
                <Button
                    type="button"
                    variant="ghost"
                    disabled={channels.isFetching}
                    onClick={() => void channels.refetch()}
                >
                    <RefreshCcw aria-hidden="true" /> Refresh channels
                </Button>
            </div>
            {channels.isSuccess && !channels.data.some((channel) => channel.configured || channel.linked) && (
                <p role="status">No messaging provider configured</p>
            )}
            <ResponsiveCardGrid columns={2}>
                {PROVIDERS.map((provider) => (
                    <ChannelCard
                        key={`${userId}-${provider}`}
                        provider={provider}
                        channel={channels.data?.find((channel) => channel.provider === provider)}
                        userId={userId}
                        isAdmin={isAdmin}
                        health={health.data}
                        healthLoading={health.isPending}
                        healthFailed={health.isError}
                        channelLoading={channels.isPending}
                    />
                ))}
            </ResponsiveCardGrid>
        </div>
    );
}
