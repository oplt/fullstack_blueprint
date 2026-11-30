import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link2, MessageCircle, RefreshCcw, Send, Settings2, Unlink } from "lucide-react";
import { useCallback, useRef, useState } from "react";
import { messagingApi, type Channel, type Pair, type Provider } from "@/api/messaging";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle, DialogTrigger } from "@/components/ui/dialog";
import { Textarea } from "@/components/ui/textarea";
import { queryKeys } from "@/lib/queryKeys";
import { MessagingInstallations } from "./MessagingInstallations";
import { PairingPanel } from "./PairingPanel";
import { errorText, PROVIDER_LABELS } from "./messagingModel";

const PROVIDERS: Provider[] = ["telegram", "whatsapp"];
const DESCRIPTIONS: Record<Provider, string> = {
    telegram: "Private chat with your Telegram bot.",
    whatsapp: "Two-way messaging through WhatsApp Business.",
};

function ChannelStatus({ channel }: { channel?: Channel }) {
    if (!channel) return <Badge variant="outline">Unavailable</Badge>;
    if (channel.delivery_allowed === false) return <Badge variant="warning">Policy blocked</Badge>;
    if (channel.link_status === "requires_repair") return <Badge variant="warning">Re-link required</Badge>;
    if (!channel.configured) return <Badge variant="outline">Not configured</Badge>;
    if (!channel.linked) return <Badge variant="outline">Not linked</Badge>;
    if (channel.window_open === false) return <Badge variant="warning">Window closed</Badge>;
    return <Badge variant="success">Linked</Badge>;
}

function useRefreshMessaging(userId: string) {
    const client = useQueryClient();
    return useCallback(async () => {
        await Promise.all([
            client.invalidateQueries({ queryKey: queryKeys.messaging.channels(userId) }),
            client.invalidateQueries({ queryKey: queryKeys.messaging.messages(userId) }),
            client.invalidateQueries({ queryKey: queryKeys.messaging.health }),
        ]);
    }, [client, userId]);
}

function SendForm({ channel, userId }: { channel: Channel; userId: string }) {
    const [text, setText] = useState("");
    const attempt = useRef<{ text: string; id: string } | null>(null);
    const refresh = useRefreshMessaging(userId);
    const send = useMutation({
        mutationFn: (value: { text: string; id: string }) => messagingApi.send(channel.provider, value.text, value.id),
        onSuccess: async () => { setText(""); attempt.current = null; await refresh(); },
    });
    const allowed = channel.configured && channel.linked && channel.window_open !== false && channel.delivery_allowed !== false;
    function submit() {
        const value = text.trim();
        if (!allowed || !value || send.isPending) return;
        if (attempt.current?.text !== value) attempt.current = { text: value, id: crypto.randomUUID() };
        send.mutate(attempt.current);
    }
    return (
        <form className="grid gap-3" onSubmit={(event) => { event.preventDefault(); submit(); }}>
            <label htmlFor={`message-${channel.provider}`} className="text-sm font-medium">Message to {channel.address_hint ?? PROVIDER_LABELS[channel.provider]}</label>
            <Textarea id={`message-${channel.provider}`} value={text} maxLength={1800} disabled={send.isPending || !allowed} onChange={(event) => { setText(event.target.value); if (send.isSuccess) send.reset(); }} />
            <p className="text-xs text-muted-foreground">{text.length}/1800 characters. Messages are queued, not sent immediately.</p>
            <Button type="submit" disabled={!allowed || !text.trim() || send.isPending}><Send aria-hidden="true" /> {send.isPending ? "Queuing…" : "Send message"}</Button>
            {send.isSuccess && <p role="status">Message queued.</p>}
            {send.isError && <p role="alert">{errorText(send.error)}</p>}
        </form>
    );
}

function Disconnect({ channel, userId }: { channel: Channel; userId: string }) {
    const [confirm, setConfirm] = useState(false);
    const refresh = useRefreshMessaging(userId);
    const disconnect = useMutation({ mutationFn: () => messagingApi.disconnect(channel.provider), onSuccess: refresh });
    if (!confirm) return <Button type="button" variant="outline" onClick={() => setConfirm(true)}><Unlink aria-hidden="true" /> Disconnect</Button>;
    return (
        <div className="grid gap-2 border-t border-border pt-3">
            <p>Disconnecting cancels queued work. In-flight delivery may already have reached the provider.</p>
            <div className="flex flex-wrap gap-2">
                <Button type="button" variant="destructive" disabled={disconnect.isPending} onClick={() => disconnect.mutate()}>Confirm disconnect</Button>
                <Button type="button" variant="ghost" disabled={disconnect.isPending} onClick={() => setConfirm(false)}>Cancel</Button>
            </div>
            {disconnect.isError && <p role="alert">{errorText(disconnect.error)}</p>}
        </div>
    );
}

function ChannelDetails({ channel, userId }: { channel: Channel; userId: string }) {
    const [pair, setPair] = useState<Pair | null>(null);
    const refresh = useRefreshMessaging(userId);
    return (
        <div className="grid gap-4">
            {channel.delivery_allowed === false && <p role="status">External delivery is blocked by the active processing policy.</p>}
            {channel.window_open === false && channel.linked && <p role="status">Send a message to the WhatsApp business number first to reopen the customer service window.</p>}
            {channel.linked ? <><SendForm channel={channel} userId={userId} /><Disconnect channel={channel} userId={userId} /></> : channel.configured ? <PairingPanel channel={channel} userId={userId} pair={pair} onPair={setPair} onDone={refresh} /> : <p role="status">Ask an administrator to configure this provider.</p>}
        </div>
    );
}

function ChannelCard({ provider, channel, userId, isAdmin }: { provider: Provider; channel?: Channel; userId: string; isAdmin: boolean }) {
    const Icon = provider === "telegram" ? Send : MessageCircle;
    const label = PROVIDER_LABELS[provider];
    return (
        <Card as="article" className="min-w-0">
            <CardHeader>
                <div className="flex min-w-0 items-start gap-3">
                    <span className="flex size-10 shrink-0 items-center justify-center rounded-lg border border-border bg-muted"><Icon aria-hidden="true" /></span>
                    <div className="grid min-w-0 flex-1 gap-1"><CardTitle as="h3">{label}</CardTitle><CardDescription>{DESCRIPTIONS[provider]}</CardDescription></div>
                    <ChannelStatus channel={channel} />
                </div>
            </CardHeader>
            <CardContent className="grid gap-3">
                <dl className="grid gap-2 text-sm">
                    <div className="flex flex-wrap justify-between gap-2"><dt className="text-muted-foreground">Linked account</dt><dd>{channel?.linked ? channel.address_hint ?? "Linked" : "None"}</dd></div>
                    <div className="flex flex-wrap justify-between gap-2"><dt className="text-muted-foreground">Provider account</dt><dd className="break-all">{channel?.installation_hint ?? "—"}</dd></div>
                    <div className="flex flex-wrap justify-between gap-2"><dt className="text-muted-foreground">Last incoming</dt><dd>{channel?.linked && channel.last_inbound_at ? new Date(channel.last_inbound_at).toLocaleString() : "—"}</dd></div>
                </dl>
                {channel?.window_open === false && channel.linked && <p className="text-xs text-muted-foreground">WhatsApp free-form sending is unavailable until the phone messages the business.</p>}
                <div className="flex flex-wrap gap-2">
                    {channel && (channel.configured || channel.linked) && <Dialog>
                        <DialogTrigger render={<Button type="button" variant="default" aria-label={`${channel.linked ? "Manage" : "Link"} ${label}`} disabled={!channel.linked && channel.delivery_allowed === false} />}>
                            {channel.linked ? <MessageCircle aria-hidden="true" /> : <Link2 aria-hidden="true" />} {channel.linked ? "Manage" : "Link phone"}
                        </DialogTrigger>
                        <DialogContent className="max-w-lg"><DialogHeader><DialogTitle>{label} account</DialogTitle><DialogDescription>Pair, send messages or disconnect your linked account.</DialogDescription></DialogHeader><ChannelDetails channel={channel} userId={userId} /></DialogContent>
                    </Dialog>}
                    {isAdmin && <Dialog>
                        <DialogTrigger render={<Button type="button" variant="outline" aria-label={`Configure ${label}`} />}><Settings2 aria-hidden="true" /> Configure</DialogTrigger>
                        <DialogContent className="max-w-lg"><DialogHeader><DialogTitle>Configure {label}</DialogTitle><DialogDescription>Manage provider credentials and callback settings. Credentials stay on the server.</DialogDescription></DialogHeader><MessagingInstallations provider={provider} userId={userId} /></DialogContent>
                    </Dialog>}
                    {!isAdmin && !channel?.configured && !channel?.linked && <p className="text-sm text-muted-foreground">Administrator setup required.</p>}
                </div>
            </CardContent>
        </Card>
    );
}

export function MessagingChannels({ userId, isAdmin = false }: { userId: string; isAdmin?: boolean }) {
    const channels = useQuery({ queryKey: queryKeys.messaging.channels(userId), queryFn: ({ signal }) => messagingApi.channels(signal), refetchInterval: 15_000, refetchIntervalInBackground: false });
    if (channels.isPending) return <p role="status">Loading messaging channels…</p>;
    if (channels.isError) return <div role="alert" className="grid gap-2"><p>{errorText(channels.error)}</p><Button onClick={() => void channels.refetch()}>Retry</Button></div>;
    return (
        <div className="grid gap-3">
            <div className="flex justify-end"><Button type="button" variant="ghost" disabled={channels.isFetching} onClick={() => void channels.refetch()}><RefreshCcw aria-hidden="true" /> Refresh channels</Button></div>
            {!channels.data.some((channel) => channel.configured || channel.linked) && <p role="status">No messaging provider configured</p>}
            <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
                {PROVIDERS.map((provider) => <ChannelCard key={`${userId}-${provider}`} provider={provider} channel={channels.data.find((channel) => channel.provider === provider)} userId={userId} isAdmin={isAdmin} />)}
            </div>
        </div>
    );
}
