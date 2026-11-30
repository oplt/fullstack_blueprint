import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useRef, useState } from "react";
import { messagingApi, type Channel, type Message } from "@/api/messaging";
import { Button } from "@/components/ui/button";
import { queryKeys } from "@/lib/queryKeys";
import { errorText } from "./messagingModel";

function canResend(message: Message, channel?: Channel): channel is Channel {
    return Boolean(
        channel?.linked &&
        channel.configured &&
        channel.window_open !== false &&
        channel.delivery_allowed !== false &&
        (channel.installation_id ?? null) === (message.installation_id ?? null),
    );
}

export function ResendMessage({ message, channel, userId }: { message: Message; channel?: Channel; userId: string }) {
    const [confirmed, setConfirmed] = useState(false);
    const requestId = useRef<string | null>(null);
    const client = useQueryClient();
    const text = message.direction === "outbound" ? message.text : message.reply;
    const send = useMutation({
        mutationFn: () => {
            requestId.current ??= crypto.randomUUID();
            return messagingApi.send(message.provider, text ?? "", requestId.current);
        },
        onSuccess: async () => {
            setConfirmed(false);
            await client.invalidateQueries({ queryKey: queryKeys.messaging.messages(userId) });
        },
    });
    if (!canResend(message, channel) || !text)
        return (
            <p className="text-xs text-muted-foreground">
                Re-link the same provider account and open its conversation window before resending.
            </p>
        );
    if (send.isSuccess) return <p role="status">New message queued.</p>;
    return (
        <div className="grid gap-2">
            {!confirmed ? (
                <Button variant="outline" onClick={() => setConfirmed(true)}>
                    Review resend
                </Button>
            ) : (
                <>
                    <p>
                        This may send a duplicate. Check the phone first. Send this text to{" "}
                        {channel.address_hint ?? channel.provider}?
                    </p>
                    <p className="whitespace-pre-wrap text-sm text-muted-foreground">{text}</p>
                    <Button disabled={send.isPending} onClick={() => send.mutate()}>
                        Confirm new delivery
                    </Button>
                    <Button variant="ghost" disabled={send.isPending} onClick={() => setConfirmed(false)}>
                        Cancel
                    </Button>
                </>
            )}
            {send.isError && <p role="alert">{errorText(send.error)}</p>}
        </div>
    );
}
