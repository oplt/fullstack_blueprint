import { useMutation, useQuery } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { Link2 } from "lucide-react";
import { messagingApi, type Channel, type Pair } from "@/api/messaging";
import { Button } from "@/components/ui/button";
import { NativeSelect } from "@/components/ui/native-select";
import { queryKeys } from "@/lib/queryKeys";
import { errorText, PROVIDER_LABELS } from "./messagingModel";

// eslint-disable-next-line complexity
export function PairingPanel({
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
    const [installationId, setInstallationId] = useState("");
    const [clock, setClock] = useState(Date.now);
    const [copyError, setCopyError] = useState("");
    useEffect(() => {
        if (!pair) return;
        const timer = window.setInterval(() => setClock(Date.now()), 1000);
        return () => window.clearInterval(timer);
    }, [pair]);
    const expired = Boolean(pair && Date.parse(pair.expires_at) <= clock);
    const recovery = useQuery({
        queryKey: queryKeys.messaging.pair(userId, `current:${channel.provider}`),
        queryFn: ({ signal }) => messagingApi.currentPair(channel.provider, signal),
        enabled: !pair,
        refetchInterval: (query) =>
            query.state.data?.status === "pending" || query.state.data?.status === "pending_confirmation"
                ? 5000
                : false,
    });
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
        mutationFn: () => messagingApi.pair(channel.provider, installationId || undefined),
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
            await recovery.refetch();
        },
    });
    const cancel = useMutation({
        mutationFn: (pairId: string) => messagingApi.cancelPair(pairId),
        onSuccess: () => {
            onPair(null);
            cancel.reset();
            void recovery.refetch();
        },
    });
    const error = pairing.error || confirm.error || cancel.error || status.error;
    const current = status.data;
    const readyToConfirm = current?.status === "pending_confirmation" && !expired;
    return (
        <div className="grid gap-3">
            {!pair && recovery.data?.status === "pending_confirmation" && (
                <div className="grid gap-2">
                    <p>
                        Confirm pending phone link: {recovery.data.remote_name} {recovery.data.remote_address_hint}
                    </p>
                    <Button
                        disabled={confirm.isPending || channel.delivery_allowed === false}
                        onClick={() => confirm.mutate(recovery.data?.pair_id ?? "")}
                    >
                        Confirm pending link
                    </Button>
                    <Button
                        variant="ghost"
                        disabled={cancel.isPending}
                        onClick={() => cancel.mutate(recovery.data?.pair_id ?? "")}
                    >
                        Cancel pending link
                    </Button>
                </div>
            )}
            {!pair && (channel.installations?.length ?? 0) > 0 && (
                <label className="grid gap-2">
                    Provider account
                    <NativeSelect
                        aria-label="Provider account"
                        value={installationId}
                        onChange={(event) => setInstallationId(event.target.value)}
                    >
                        <option value="">Select an account</option>
                        {channel.installations?.map((item) => (
                            <option key={item.id} value={item.id}>
                                {item.label}
                            </option>
                        ))}
                    </NativeSelect>
                </label>
            )}
            {!pair ? (
                <Button
                    disabled={
                        channel.delivery_allowed === false ||
                        pairing.isPending ||
                        ((channel.installations?.length ?? 0) > 1 && !installationId)
                    }
                    onClick={() => pairing.mutate()}
                >
                    <Link2 /> Generate pairing command
                </Button>
            ) : (
                <div className="grid gap-3">
                    <p className="text-sm text-muted-foreground">
                        Send this exact command to {PROVIDER_LABELS[channel.provider]} at {pair.destination}. It expires
                        at {new Date(pair.expires_at).toLocaleTimeString()}. Keep it private.
                    </p>
                    {expired ? (
                        <p role="status">Pairing expired. Generate a new command.</p>
                    ) : (
                        <>
                            <p className="break-all font-mono text-sm/5">{pair.command}</p>
                            <p role="timer">
                                Expires in {Math.max(0, Math.ceil((Date.parse(pair.expires_at) - clock) / 1000))}{" "}
                                seconds
                            </p>
                            <Button
                                variant="outline"
                                onClick={() => {
                                    void navigator.clipboard
                                        .writeText(pair.command)
                                        .catch(() => setCopyError("Copy failed. Select and copy the command above."));
                                }}
                            >
                                Copy command
                            </Button>
                        </>
                    )}
                    {expired && <Button onClick={() => onPair(null)}>Generate a new pairing command</Button>}
                    {copyError && <p role="alert">{copyError}</p>}
                    {current && (
                        <p role="status" className="text-sm text-muted-foreground">
                            Pairing status: {current.status}
                            {current.remote_address_hint ? ` · ${current.remote_address_hint}` : ""}
                        </p>
                    )}
                    {readyToConfirm && (
                        <div className="grid gap-3">
                            <p>
                                Confirm linking this remote account: {current?.remote_name ?? "unknown"}{" "}
                                {current?.remote_address_hint ?? ""}
                            </p>
                            <Button
                                disabled={confirm.isPending || channel.delivery_allowed === false}
                                onClick={() => confirm.mutate(pair.pair_id)}
                            >
                                Confirm link
                            </Button>
                        </div>
                    )}
                    <Button variant="ghost" disabled={cancel.isPending} onClick={() => cancel.mutate(pair.pair_id)}>
                        Cancel pairing
                    </Button>
                </div>
            )}
            {error && <p role="alert">{errorText(error)}</p>}
        </div>
    );
}
