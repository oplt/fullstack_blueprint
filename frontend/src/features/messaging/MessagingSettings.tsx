import { useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link2, MessageCircle, Send, Unlink } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Textarea } from "@/components/ui/textarea";
import { messagingApi, type Channel, type Pair, type Provider } from "@/api/messaging";

const labels: Record<Provider, string> = { telegram: "Telegram", whatsapp: "WhatsApp" };
const channelQueryKey = (userId: string) => ["messaging", userId, "channels"] as const;
const messageQueryKey = (userId: string) => ["messaging", userId, "messages"] as const;
const errorText = (error: unknown) => (error instanceof Error ? error.message : "Request failed");

// eslint-disable-next-line complexity
function ChannelCard({ channel, userId }: { channel: Channel; userId: string }) {
    const channelKey = channelQueryKey(userId);
    const messageKey = messageQueryKey(userId);
    const queryClient = useQueryClient();
    const [pair, setPair] = useState<Pair | null>(null);
    const [text, setText] = useState("");
    const [confirmDisconnect, setConfirmDisconnect] = useState(false);
    const attempt = useRef<{ text: string; id: string } | null>(null);
    const refresh = async () => {
        await Promise.all([
            queryClient.invalidateQueries({ queryKey: channelKey }),
            queryClient.invalidateQueries({ queryKey: messageKey }),
        ]);
    };
    const pairing = useMutation({ mutationFn: () => messagingApi.pair(channel.provider), onSuccess: setPair });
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
    const submit = () => {
        const value = text.trim();
        if (!value || send.isPending) return;
        if (attempt.current?.text !== value) attempt.current = { text: value, id: crypto.randomUUID() };
        send.mutate(attempt.current);
    };
    const busy = pairing.isPending || disconnect.isPending || send.isPending;
    const error = pairing.error || disconnect.error || send.error;
    return (
        <Card>
            <CardHeader>
                <CardTitle as="h3">{labels[channel.provider]}</CardTitle>
                <CardDescription>
                    {!channel.configured
                        ? "Provider not configured"
                        : channel.linked
                          ? `Connected ${channel.address_hint ?? ""}`
                          : "Not connected"}
                </CardDescription>
            </CardHeader>
            <CardContent className="grid gap-ui-md">
                {!channel.linked && channel.configured && (
                    <>
                        <Button disabled={busy} onClick={() => pairing.mutate()}>
                            <Link2 /> Generate pairing command
                        </Button>
                        {pair && (
                            <div className="grid gap-ui-sm">
                                <p>
                                    Open {labels[channel.provider]} and send this exact command to {pair.destination}.
                                    It expires at {new Date(pair.expires_at).toLocaleTimeString()}. Keep it private.
                                </p>
                                <p className="break-all font-mono">{pair.command}</p>
                                <Button variant="outline" onClick={() => void refresh()}>
                                    Check connection
                                </Button>
                                <Button variant="ghost" onClick={() => setPair(null)}>
                                    Hide command
                                </Button>
                            </div>
                        )}
                    </>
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
                                <label htmlFor={`message-${channel.provider}`}>
                                    Send a message to your linked account
                                </label>
                                <Textarea
                                    id={`message-${channel.provider}`}
                                    value={text}
                                    maxLength={1800}
                                    disabled={busy}
                                    onChange={(event) => setText(event.target.value)}
                                />
                                {channel.provider === "whatsapp" && (
                                    <p>Free-form messages require an open WhatsApp customer service window.</p>
                                )}
                                <Button type="submit" disabled={busy || !text.trim()}>
                                    <Send /> Send message
                                </Button>
                            </form>
                        )}
                        {!confirmDisconnect ? (
                            <Button variant="outline" disabled={busy} onClick={() => setConfirmDisconnect(true)}>
                                <Unlink /> Disconnect
                            </Button>
                        ) : (
                            <div className="grid gap-ui-sm">
                                <p>
                                    Disconnecting removes the link and its messaging history. In-flight delivery may
                                    already have been accepted.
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
                {send.isSuccess && <p role="status">Message queued. Check activity for the result.</p>}
            </CardContent>
        </Card>
    );
}

// eslint-disable-next-line complexity
export function MessagingSettings({ userId }: { userId: string }) {
    const channelKey = channelQueryKey(userId);
    const messageKey = messageQueryKey(userId);
    const channels = useQuery({
        queryKey: channelKey,
        gcTime: 0,
        queryFn: ({ signal }) => messagingApi.channels(signal),
        refetchInterval: 5000,
    });
    const messages = useQuery({
        queryKey: messageKey,
        gcTime: 0,
        queryFn: ({ signal }) => messagingApi.messages(signal),
        enabled: channels.isSuccess && channels.data.some((c) => c.linked),
        refetchInterval: 5000,
    });
    if (channels.isPending) return <p role="status">Loading messaging channels…</p>;
    if (channels.isError)
        return (
            <div role="alert">
                <p>{errorText(channels.error)}</p>
                <Button onClick={() => void channels.refetch()}>Retry</Button>
            </div>
        );
    if (!channels.data.some((c) => c.configured || c.linked))
        return (
            <section className="grid gap-ui-md" aria-label="Messaging integrations">
                <h2 className="flex items-center gap-ui-sm">
                    <MessageCircle /> Messaging integrations
                </h2>
                <Card>
                    <CardHeader>
                        <CardTitle as="h3">No messaging provider configured</CardTitle>
                        <CardDescription>
                            Add Telegram or WhatsApp credentials and enable messaging to link an account.
                        </CardDescription>
                    </CardHeader>
                </Card>
            </section>
        );
    return (
        <section className="grid gap-ui-md" aria-label="Messaging integrations">
            <h2 className="flex items-center gap-ui-sm">
                <MessageCircle /> Messaging integrations
            </h2>
            {channels.data.map((channel) => (
                <ChannelCard
                    key={`${userId}-${channel.provider}-${channel.linked}`}
                    channel={channel}
                    userId={userId}
                />
            ))}
            {channels.data.some((c) => c.linked) && (
                <Card>
                    <CardHeader>
                        <CardTitle as="h3">Recent activity</CardTitle>
                        <CardDescription>
                            Sent means accepted by the provider; uncertain messages are not automatically retried.
                        </CardDescription>
                    </CardHeader>
                    <CardContent className="grid gap-ui-sm">
                        {messages.isPending && <p>Loading activity…</p>}
                        {messages.isError && <p role="alert">{errorText(messages.error)}</p>}
                        {messages.data?.length === 0 && <p>No messages yet.</p>}
                        {messages.data?.map((message) => (
                            <article key={message.id} className="grid gap-ui-sm border-b pb-ui-sm">
                                <p>
                                    {labels[message.provider]} · {message.direction} · {message.status} ·{" "}
                                    {new Date(message.created_at).toLocaleString()}
                                </p>
                                <p className="whitespace-pre-wrap break-words">{message.text}</p>
                                {message.reply && (
                                    <p className="whitespace-pre-wrap break-words">AI: {message.reply}</p>
                                )}
                                {message.error && <p>{message.error}</p>}
                            </article>
                        ))}
                    </CardContent>
                </Card>
            )}
        </section>
    );
}
