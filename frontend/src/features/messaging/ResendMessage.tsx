import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { RotateCcw, XCircle } from "lucide-react";
import { useRef, useState } from "react";
import { messagingApi, type Channel, type Message } from "@/api/messaging";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import {
    Dialog,
    DialogContent,
    DialogDescription,
    DialogHeader,
    DialogTitle,
    DialogTrigger,
} from "@/components/ui/dialog";
import { queryKeys } from "@/lib/queryKeys";
import { errorText } from "./messagingModel";

const CANCELLABLE = new Set(["pending", "generating", "ready_to_send"]);

function useMessagingHealth(userId: string) {
    return useQuery({
        queryKey: queryKeys.messaging.health(userId),
        queryFn: ({ signal }) => messagingApi.health(signal),
        refetchInterval: 30_000,
        refetchIntervalInBackground: false,
    });
}

function useRefreshHistory(userId: string) {
    const client = useQueryClient();
    return async () => {
        await Promise.all([
            client.invalidateQueries({ queryKey: queryKeys.messaging.messages(userId) }),
            client.invalidateQueries({ queryKey: queryKeys.messaging.channels(userId) }),
            client.invalidateQueries({ queryKey: queryKeys.messaging.health(userId) }),
        ]);
    };
}

/** Explicit, owner-scoped resend bound to the original reviewed phone. */
function resendEligible(message: Message): boolean {
    return message.direction === "outbound" && (message.status === "uncertain" || message.status === "failed");
}

function channelMatchesMessage(channel: Channel | undefined, message: Message): boolean {
    return (
        !!message.binding_id &&
        channel?.binding_id === message.binding_id &&
        (channel?.installation_id ?? null) === (message.installation_id ?? null) &&
        channel?.provider === message.provider
    );
}

function channelUsable(channel: Channel | undefined): boolean {
    return (
        channel?.linked === true &&
        channel.configured === true &&
        channel.window_open !== false &&
        channel.delivery_allowed !== false
    );
}

function canResend(message: Message, channel: Channel | undefined, resendEnabled?: boolean): boolean {
    return (
        resendEnabled === true &&
        !!message.binding_id &&
        channelMatchesMessage(channel, message) &&
        channelUsable(channel)
    );
}

function destinationLabel(channel: Channel | undefined): string {
    return channel?.address_hint ?? "the original linked phone";
}

export function ResendMessage({ message, channel, userId }: { message: Message; channel?: Channel; userId: string }) {
    const health = useMessagingHealth(userId);
    const refresh = useRefreshHistory(userId);
    const bindingId = message.binding_id ?? null;
    // One stable request ID per unresolved owner/message/binding action. Closing
    // and reopening the dialog or retrying after an error must reuse it. A
    // confirmed success (or a different action scope) creates a fresh ID.
    const attemptKey = `${userId}:${message.id}:${bindingId ?? ""}`;
    const [open, setOpen] = useState(false);
    const [acknowledgedKey, setAcknowledgedKey] = useState<string | null>(null);
    const acknowledged = acknowledgedKey === attemptKey;
    const attemptRef = useRef<{ key: string; id: string } | null>(null);
    const submittingRef = useRef(false);
    const resend = useMutation({
        gcTime: 0,
        retry: false,
        mutationFn: (requestId: string) =>
            messagingApi.resend(message.id, {
                request_id: requestId,
                binding_id: bindingId!,
                acknowledge_duplicate: true,
            }),
        onSuccess: async (_job, requestId) => {
            submittingRef.current = false;
            // Clear the stored request ID only on confirmed success so that a
            // subsequent resend of the same action reuses the same idempotency key.
            if (attemptRef.current?.id === requestId) attemptRef.current = null;
            setOpen(false);
            setAcknowledgedKey(null);
            await refresh();
        },
        onError: () => {
            submittingRef.current = false;
        },
    });
    if (!resendEligible(message)) return null;
    if (!canResend(message, channel, health.data?.resend_enabled)) {
        return (
            <p className="text-xs text-muted-foreground">
                Manual resend is disabled. Check the original phone before composing a new message.
            </p>
        );
    }
    const destination = destinationLabel(channel);
    function requestId(): string {
        // Reuse the stored request ID if the scope (user/message/binding) has not
        // changed; only generate a fresh UUID when the action scope changes.
        if (!attemptRef.current || attemptRef.current.key !== attemptKey) {
            attemptRef.current = { key: attemptKey, id: crypto.randomUUID() };
        }
        return attemptRef.current.id;
    }
    function submitResend() {
        if (!acknowledged || resend.isPending || submittingRef.current) return;
        submittingRef.current = true;
        resend.mutate(requestId());
    }
    function changeOpen(next: boolean) {
        setOpen(next);
        if (!next) setAcknowledgedKey(null);
    }
    return (
        <Dialog open={open} onOpenChange={changeOpen}>
            <DialogTrigger render={<Button type="button" variant="outline" size="sm" />}>
                <RotateCcw aria-hidden="true" /> Resend explicitly
            </DialogTrigger>
            <DialogContent>
                <DialogHeader>
                    <DialogTitle>Resend to {destination}?</DialogTitle>
                    <DialogDescription>
                        The original delivery may already have reached the provider. Resending can create a duplicate.
                        The new message keeps the original reviewed phone binding and is blocked if that binding
                        changed. Reloading the page clears this retry identity; review history before starting another
                        resend.
                    </DialogDescription>
                </DialogHeader>
                <label className="flex items-start gap-2 text-sm">
                    <Checkbox
                        checked={acknowledged}
                        onCheckedChange={(value) => setAcknowledgedKey(value ? attemptKey : null)}
                    />
                    I understand this explicit resend may duplicate the original message.
                </label>
                {resend.isError && <p role="alert">{errorText(resend.error)}</p>}
                <div className="flex flex-wrap gap-2">
                    <Button type="button" disabled={!acknowledged || resend.isPending} onClick={submitResend}>
                        {resend.isPending ? "Queuing resend…" : "Confirm resend"}
                    </Button>
                    <Button type="button" variant="ghost" onClick={() => changeOpen(false)}>
                        Cancel
                    </Button>
                </div>
            </DialogContent>
        </Dialog>
    );
}

/** Cancel only work that has not started provider delivery. */
export function CancelMessage({ message, userId }: { message: Message; userId: string }) {
    const health = useMessagingHealth(userId);
    const refresh = useRefreshHistory(userId);
    const [confirming, setConfirming] = useState(false);
    const cancel = useMutation({
        gcTime: 0,
        retry: false,
        mutationFn: () => messagingApi.cancel(message.id),
        onSuccess: async () => {
            setConfirming(false);
            await refresh();
        },
    });
    if (!health.data?.cancel_enabled || !CANCELLABLE.has(message.status)) return null;
    if (!confirming) {
        return (
            <Button type="button" variant="ghost" size="sm" onClick={() => setConfirming(true)}>
                <XCircle aria-hidden="true" /> Cancel queued message
            </Button>
        );
    }
    return (
        <div className="grid gap-2 border-t border-border pt-2">
            <p className="text-xs text-muted-foreground">
                Cancellation is only available before provider delivery starts. In-flight sends may already be accepted.
            </p>
            <div className="flex flex-wrap gap-2">
                <Button type="button" variant="destructive" disabled={cancel.isPending} onClick={() => cancel.mutate()}>
                    {cancel.isPending ? "Cancelling…" : "Confirm cancel"}
                </Button>
                <Button type="button" variant="ghost" onClick={() => setConfirming(false)}>
                    Keep message
                </Button>
            </div>
            {cancel.isError && <p role="alert">{errorText(cancel.error)}</p>}
        </div>
    );
}
