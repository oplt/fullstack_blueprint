import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { RotateCcw, XCircle } from "lucide-react";
import { useState } from "react";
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
export function ResendMessage({ message, channel, userId }: { message: Message; channel?: Channel; userId: string }) {
    const health = useMessagingHealth(userId);
    const refresh = useRefreshHistory(userId);
    const [open, setOpen] = useState(false);
    const [acknowledged, setAcknowledged] = useState(false);
    const bindingId = message.binding_id ?? null;
    const eligible = message.status === "uncertain" || message.status === "failed";
    const resend = useMutation({
        gcTime: 0,
        retry: false,
        mutationFn: () =>
            messagingApi.resend(message.id, {
                request_id: crypto.randomUUID(),
                binding_id: bindingId!,
                acknowledge_duplicate: true,
            }),
        onSuccess: async () => {
            setOpen(false);
            setAcknowledged(false);
            await refresh();
        },
    });
    if (!eligible) return null;
    const bindingMatches = !channel?.installation_id || channel.installation_id === message.installation_id;
    if (!health.data?.resend_enabled || !bindingId || !bindingMatches) {
        return (
            <p className="text-xs text-muted-foreground">
                Manual resend is disabled. Check the original phone before composing a new message.
            </p>
        );
    }
    const destination = channel?.address_hint ?? "the original linked phone";
    return (
        <Dialog open={open} onOpenChange={setOpen}>
            <DialogTrigger render={<Button type="button" variant="outline" size="sm" />}>
                <RotateCcw aria-hidden="true" /> Resend explicitly
            </DialogTrigger>
            <DialogContent>
                <DialogHeader>
                    <DialogTitle>Resend to {destination}?</DialogTitle>
                    <DialogDescription>
                        The original delivery may already have reached the provider. Resending can create a duplicate.
                        The new message keeps the original reviewed phone binding and is blocked if that binding
                        changed.
                    </DialogDescription>
                </DialogHeader>
                <label className="flex items-start gap-2 text-sm">
                    <Checkbox checked={acknowledged} onCheckedChange={(value) => setAcknowledged(Boolean(value))} />I
                    understand this explicit resend may duplicate the original message.
                </label>
                {resend.isError && <p role="alert">{errorText(resend.error)}</p>}
                <div className="flex flex-wrap gap-2">
                    <Button type="button" disabled={!acknowledged || resend.isPending} onClick={() => resend.mutate()}>
                        {resend.isPending ? "Queuing resend…" : "Confirm resend"}
                    </Button>
                    <Button type="button" variant="ghost" onClick={() => setOpen(false)}>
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
