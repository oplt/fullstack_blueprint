import { PairingPanel } from "./PairingPanel";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { MessageCircle, Send, Unlink } from "lucide-react";
import { useRef, useState } from "react";

import { messagingApi, type Channel, type Pair } from "@/api/messaging";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Textarea } from "@/components/ui/textarea";
import { queryKeys } from "@/lib/queryKeys";

import { errorText, PROVIDER_LABELS } from "./messagingModel";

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
        mutationFn: (value: { text: string; id: string }) => messagingApi.send(channel.provider, value.text, value.id),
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
            <CardContent className="grid gap-3">
                {channel.delivery_allowed === false && (
                    <p role="status">External delivery is blocked by the active processing policy.</p>
                )}
                {channel.link_status && channel.link_status !== "active" && (
                    <Badge variant="outline">{channel.link_status.replaceAll("_", " ")}</Badge>
                )}
                {channel.installation_hint && (
                    <p className="text-xs text-muted-foreground">Provider account: {channel.installation_hint}</p>
                )}
                {channel.window_open === false && channel.linked && (
                    <p role="status" className="text-xs text-muted-foreground">
                        The WhatsApp 24-hour window is closed. Ask the user to message the business number before
                        sending a free-form reply.
                    </p>
                )}
                {!channel.linked && channel.configured && (
                    <PairingPanel channel={channel} userId={userId} pair={pair} onPair={setPair} onDone={refresh} />
                )}
                {channel.linked && (
                    <>
                        {channel.configured && (
                            <form
                                className="grid gap-3"
                                onSubmit={(event) => {
                                    event.preventDefault();
                                    submit();
                                }}
                            >
                                <label
                                    htmlFor={`message-${channel.provider}`}
                                    className="flex w-fit gap-2 leading-snug group-data-[disabled=true]/field:opacity-50 has-data-checked:border-primary/30 has-data-checked:bg-primary/5 has-[>[data-slot=field]]:rounded-lg has-[>[data-slot=field]]:border has-[>[data-slot=field]]:not-has-[:disabled,[data-disabled]]:hover:bg-muted/50 has-[>[data-slot=field]]:has-[:focus-visible]:border-ring has-[>[data-slot=field]]:has-[:focus-visible]:ring-3 has-[>[data-slot=field]]:has-[:focus-visible]:ring-ring/50 *:data-[slot=field]:p-2.5 dark:has-data-checked:border-primary/20 dark:has-data-checked:bg-primary/10 has-[>[data-slot=field]]:w-full has-[>[data-slot=field]]:flex-col"
                                >
                                    Send a message to your linked account
                                </label>
                                <Textarea
                                    id={`message-${channel.provider}`}
                                    value={text}
                                    maxLength={1800}
                                    disabled={busy}
                                    onChange={(event) => setText(event.target.value)}
                                />
                                <Button
                                    type="submit"
                                    disabled={
                                        busy ||
                                        !text.trim() ||
                                        channel.window_open === false ||
                                        channel.delivery_allowed === false
                                    }
                                >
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
                            <div className="grid gap-3">
                                <p>
                                    Disconnecting cancels queued work and preserves activity history until retention
                                    cleanup. An in-flight delivery may already have been accepted by the provider.
                                </p>
                                <Button variant="destructive" disabled={busy} onClick={() => disconnect.mutate()}>
                                    Confirm disconnect
                                </Button>
                                <Button variant="ghost" disabled={busy} onClick={() => setConfirmDisconnect(false)}>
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
            <div role="alert" className="grid gap-3">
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
                        <span className="flex items-center gap-3">
                            <MessageCircle /> No messaging provider configured
                        </span>
                    </CardTitle>
                    <CardDescription>
                        An administrator must add Telegram or WhatsApp provider credentials before accounts can link a
                        phone.
                    </CardDescription>
                </CardHeader>
            </Card>
        );
    }
    return (
        <div className="grid gap-4">
            {channels.data.map((channel) => (
                <ChannelCard key={`${userId}-${channel.provider}`} channel={channel} userId={userId} />
            ))}
            <Button
                variant="ghost"
                onClick={() => void queryClient.invalidateQueries({ queryKey: queryKeys.messaging.channels(userId) })}
            >
                Refresh channels
            </Button>
        </div>
    );
}
