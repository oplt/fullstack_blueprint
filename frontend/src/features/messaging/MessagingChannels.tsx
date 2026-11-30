import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link2, MessageCircle, Send, Unlink } from "lucide-react";
import { useRef, useState } from "react";

import { messagingApi, type Channel, type Pair } from "@/api/messaging";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Textarea } from "@/components/ui/textarea";
import { queryKeys } from "@/lib/queryKeys";

import { errorText, PROVIDER_LABELS } from "./messagingModel";

// eslint-disable-next-line complexity
function PairingPanel({
    channel,
    userId,
    pair,
    onPair,
    onDone,
}: {
    channel: Channel;
    userId: string;
    pair: Pair | null;
    onPair: (pair: Pair | null) => void;
    onDone: () => Promise<void>;
}) {
    const status = useQuery({
        queryKey: queryKeys.messaging.pair(userId, pair?.pair_id ?? "none"),
        queryFn: ({ signal }) => messagingApi.pairStatus(pair?.pair_id ?? "", signal),
        enabled: Boolean(pair?.pair_id),
        refetchInterval: (queryState) => {
            const value = queryState.state.data?.status;
            return value === "pending" || value === "pending_confirmation" ? 3000 : false;
        },
    });
    const pairing = useMutation({
        mutationFn: () => messagingApi.pair(channel.provider),
        onSuccess: (value) => {
            onPair(value);
            pairing.reset();
        },
    });
    const confirm = useMutation({
        mutationFn: (pairId: string) => messagingApi.confirmPair(pairId),
        onSuccess: async () => {
            onPair(null);
            confirm.reset();
            await onDone();
        },
    });
    const cancel = useMutation({
        mutationFn: (pairId: string) => messagingApi.cancelPair(pairId),
        onSuccess: () => {
            onPair(null);
            cancel.reset();
        },
    });
    const error = pairing.error || confirm.error || cancel.error || status.error;
    const current = status.data;
    const readyToConfirm = current?.status === "pending_confirmation";
    return (
        <div className="grid gap-ui-sm">
            {!pair ? (
                <Button disabled={pairing.isPending} onClick={() => pairing.mutate()}>
                    <Link2 /> Generate pairing command
                </Button>
            ) : (
                <div className="grid gap-ui-sm">
                    <p className="ds-muted-copy">
                        Send this exact command to {PROVIDER_LABELS[channel.provider]} at {pair.destination}. It
                        expires at {new Date(pair.expires_at).toLocaleTimeString()}. Keep it private.
                    </p>
                    <p className="break-all font-mono text-body-md">{pair.command}</p>
                    {current && (
                        <p role="status" className="ds-muted-copy">
                            Pairing status: {current.status}
                            {current.remote_address_hint ? ` · ${current.remote_address_hint}` : ""}
                        </p>
                    )}
                    {readyToConfirm && (
                        <div className="grid gap-ui-sm">
                            <p>
                                Confirm linking this remote account: {current?.remote_name ?? "unknown"}{" "}
                                {current?.remote_address_hint ?? ""}
                            </p>
                            <Button disabled={confirm.isPending} onClick={() => confirm.mutate(pair.pair_id)}>
                                Confirm link
                            </Button>
                        </div>
                    )}
                    <Button
                        variant="ghost"
                        disabled={cancel.isPending}
                        onClick={() => cancel.mutate(pair.pair_id)}
                    >
                        Cancel pairing
                    </Button>
                </div>
            )}
            {error && <p role="alert">{errorText(error)}</p>}
        </div>
    );
}

// eslint-disable-next-line complexity
function ChannelCard({ channel, userId }: { channel: Channel; userId: string }) {
    const queryClient = useQueryClient();
    const [pair, setPair] = useState<Pair | null>(null);
    const [text, setText] = useState("");
    const [confirmDisconnect, setConfirmDisconnect] = useState(false);
    const attempt = useRef<{ text: string; id: string } | null>(null);

    async function refresh() {
        await Promise.all([
            queryClient.invalidateQueries({ queryKey: queryKeys.messaging.channels(userId) }),
            queryClient.invalidateQueries({ queryKey: queryKeys.messaging.messages(userId) }),
            queryClient.invalidateQueries({ queryKey: queryKeys.messaging.health }),
        ]);
    }

    const disconnect = useMutation({
        mutationFn: () => messagingApi.disconnect(channel.provider),
        onSuccess: async () => {
            setPair(null);
            setText("");
            attempt.current = null;
            setConfirmDisconnect(false);
            await refresh();
        },
    });
    const send = useMutation({
        mutationFn: (value: { text: string; id: string }) =>
            messagingApi.send(channel.provider, value.text, value.id),
        onSuccess: async () => {
            setText("");
            attempt.current = null;
            await refresh();
        },
    });

    function submit() {
        const value = text.trim();
        if (!value || send.isPending) return;
        if (attempt.current?.text !== value) {
            attempt.current = { text: value, id: crypto.randomUUID() };
        }
        send.mutate(attempt.current);
    }

    const busy = disconnect.isPending || send.isPending;
    const error = disconnect.error || send.error;
    return (
        <Card as="article">
            <CardHeader>
                <CardTitle as="h3">{PROVIDER_LABELS[channel.provider]}</CardTitle>
                <CardDescription>
                    {!channel.configured
                        ? "Provider not configured by an administrator."
                        : channel.linked
                          ? `Connected ${channel.address_hint ?? ""}`
                          : "Not connected"}
                </CardDescription>
            </CardHeader>
            <CardContent className="grid gap-ui-sm">
                {channel.installation_hint && (
                    <p className="ds-muted-caption">Provider account: {channel.installation_hint}</p>
                )}
                {channel.window_open === false && channel.linked && (
                    <p role="status" className="ds-muted-caption">
                        The WhatsApp 24-hour window is closed. Ask the user to message the business number
                        before sending a free-form reply.
                    </p>
                )}
                {!channel.linked && channel.configured && (
                    <PairingPanel
                        channel={channel}
                        userId={userId}
                        pair={pair}
                        onPair={setPair}
                        onDone={refresh}
                    />
                )}
                {channel.linked && (
                    <>
                        {channel.configured && (
                            <form
                                className="grid gap-ui-sm"
                                onSubmit={(event) => {
                                    event.preventDefault();
                                    submit();
                                }}
                            >
                                <label htmlFor={`message-${channel.provider}`} className="ui-field-label">
                                    Send a message to your linked account
                                </label>
                                <Textarea
                                    id={`message-${channel.provider}`}
                                    value={text}
                                    maxLength={1800}
                                    disabled={busy}
                                    onChange={(event) => setText(event.target.value)}
                                />
                                <Button type="submit" disabled={busy || !text.trim()}>
                                    <Send /> {send.isPending ? "Sending…" : "Send message"}
                                </Button>
                                {send.isSuccess && <p role="status">Message queued.</p>}
                            </form>
                        )}
                        {!confirmDisconnect ? (
                            <Button variant="outline" disabled={busy} onClick={() => setConfirmDisconnect(true)}>
                                <Unlink /> Disconnect
                            </Button>
                        ) : (
                            <div className="grid gap-ui-sm">
                                <p>
                                    Disconnecting removes the link and its messaging history. An in-flight
                                    delivery may already have been accepted by the provider.
                                </p>
                                <Button variant="destructive" disabled={busy} onClick={() => disconnect.mutate()}>
                                    Confirm disconnect
                                </Button>
                                <Button
                                    variant="ghost"
                                    disabled={busy}
                                    onClick={() => setConfirmDisconnect(false)}
                                >
                                    Cancel
                                </Button>
                            </div>
                        )}
                    </>
                )}
                {error && <p role="alert">{errorText(error)}</p>}
                {channel.linked && <Badge variant="outline">Linked</Badge>}
            </CardContent>
        </Card>
    );
}

export function MessagingChannels({ userId }: { userId: string }) {
    const queryClient = useQueryClient();
    const channels = useQuery({
        queryKey: queryKeys.messaging.channels(userId),
        queryFn: ({ signal }) => messagingApi.channels(signal),
        refetchInterval: 15_000,
    });
    if (channels.isPending) return <p role="status">Loading messaging channels…</p>;
    if (channels.isError) {
        return (
            <div role="alert" className="grid gap-ui-sm">
                <p>{errorText(channels.error)}</p>
                <Button onClick={() => void channels.refetch()}>Retry</Button>
            </div>
        );
    }
    if (!channels.data.some((channel) => channel.configured || channel.linked)) {
        return (
            <Card>
                <CardHeader>
                    <CardTitle as="h3">
                        <span className="flex items-center gap-ui-sm">
                            <MessageCircle /> No messaging provider configured
                        </span>
                    </CardTitle>
                    <CardDescription>
                        An administrator must add Telegram or WhatsApp provider credentials before accounts
                        can link a phone.
                    </CardDescription>
                </CardHeader>
            </Card>
        );
    }
    return (
        <div className="grid gap-ui-md">
            {channels.data.map((channel) => (
                <ChannelCard
                    key={`${userId}-${channel.provider}-${channel.linked}-${channel.installation_hint ?? ""}`}
                    channel={channel}
                    userId={userId}
                />
            ))}
            <Button variant="ghost" onClick={() => void queryClient.invalidateQueries({ queryKey: queryKeys.messaging.channels(userId) })}>
                Refresh channels
            </Button>
        </div>
    );
}
