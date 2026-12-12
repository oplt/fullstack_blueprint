import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { Copy, Link2 } from "lucide-react";
import { messagingApi, type Channel, type Pair, type PairView } from "@/api/messaging";
import { Button } from "@/components/ui/button";
import { NativeSelect } from "@/components/ui/native-select";
import { queryKeys } from "@/lib/queryKeys";
import { errorText, PROVIDER_LABELS } from "./messagingModel";

function ActivePairing({
    channel,
    current,
    pair,
    remaining,
    id,
    busy,
    blocked,
    confirm,
    cancel,
    copyStatus,
    onCopy,
}: {
    channel: Channel;
    current?: PairView | null;
    pair: Pair | null;
    remaining: number;
    id?: string;
    busy: boolean;
    blocked: boolean;
    confirm: (id: string) => void;
    cancel: (id: string) => void;
    copyStatus: string;
    onCopy: () => void;
}) {
    let instruction;
    if (current?.status === "pending_confirmation") {
        instruction = (
            <div className="grid gap-2">
                <p>
                    Confirm this phone account: {current.remote_name ?? "Unknown name"}{" "}
                    {current.remote_address_hint ?? ""}
                </p>
                <Button type="button" disabled={busy || blocked || !id} onClick={() => id && confirm(id)}>
                    Confirm link
                </Button>
            </div>
        );
    } else if (pair) {
        instruction = (
            <div className="grid gap-2">
                <p>
                    Open {PROVIDER_LABELS[channel.provider]} and send this exact command to{" "}
                    <strong>{pair.destination}</strong>.
                </p>
                <p className="break-all rounded-md border border-border bg-muted p-3 font-mono text-sm">
                    {pair.command}
                </p>
                <Button type="button" variant="outline" onClick={onCopy}>
                    <Copy aria-hidden="true" /> Copy command
                </Button>
                {copyStatus && <p role="status">{copyStatus}</p>}
                <p role="status" className="text-sm text-muted-foreground">
                    Waiting for phone proof. Keep the command private.
                </p>
            </div>
        );
    } else {
        instruction = (
            <p>
                A pairing is already pending. The secret command is not recoverable. Send the original command, or
                cancel to generate another.
            </p>
        );
    }
    return (
        <>
            <p className="text-sm text-muted-foreground">Pairing expires in {remaining} seconds.</p>
            {instruction}
            <Button type="button" variant="ghost" disabled={busy || !id} onClick={() => id && cancel(id)}>
                Cancel pairing
            </Button>
        </>
    );
}

function GeneratePairing({
    channel,
    expires,
    current,
    installationId,
    busy,
    blocked,
    canGenerate,
    setInstallationId,
    generate,
}: {
    channel: Channel;
    expires?: string;
    current?: PairView | null;
    installationId: string;
    busy: boolean;
    blocked: boolean;
    canGenerate: boolean;
    setInstallationId: (id: string) => void;
    generate: () => void;
}) {
    return (
        <>
            <PairingTerminalStatus expires={expires} current={current} />
            <InstallationPicker channel={channel} installationId={installationId} onChange={setInstallationId} />
            <Button
                type="button"
                disabled={!pairingCanGenerate({ busy, blocked, canGenerate, channel, installationId })}
                onClick={generate}
            >
                <Link2 aria-hidden="true" /> Generate pairing command
            </Button>
        </>
    );
}

function PairingTerminalStatus({ expires, current }: { expires?: string; current?: PairView | null }) {
    if (!expires) return null;
    const message =
        current?.status === "cancelled"
            ? "Pairing cancelled."
            : current?.status === "consumed"
              ? "Phone linked."
              : "Pairing expired.";
    return <p role="status">{message}</p>;
}

function InstallationPicker({
    channel,
    installationId,
    onChange,
}: {
    channel: Channel;
    installationId: string;
    onChange: (id: string) => void;
}) {
    if (!channel.installations?.length) return null;
    return (
        <label className="grid gap-2">
            Provider account
            <NativeSelect
                aria-label="Provider account"
                value={installationId}
                onChange={(event) => onChange(event.target.value)}
            >
                <option value="">Select an account</option>
                {channel.installations.map((item) => (
                    <option key={item.id} value={item.id}>
                        {item.label}
                    </option>
                ))}
            </NativeSelect>
        </label>
    );
}

function pairingCanGenerate({
    busy,
    blocked,
    canGenerate,
    channel,
    installationId,
}: {
    busy: boolean;
    blocked: boolean;
    canGenerate: boolean;
    channel: Channel;
    installationId: string;
}): boolean {
    const requiresSelection = (channel.installations?.length ?? 0) > 1 && !installationId;
    return !busy && !blocked && canGenerate && !requiresSelection;
}

function PairingAvailability({ blocked, loading }: { blocked: boolean; loading: boolean }) {
    return (
        <>
            {blocked && (
                <p role="status">Pairing is unavailable under the current configuration or processing policy.</p>
            )}
            {loading && <p role="status">Checking pending pairing…</p>}
        </>
    );
}

function pairingIsTerminal(status?: string): boolean {
    return ["consumed", "expired", "cancelled"].includes(status ?? "");
}

function pairingIsActive(pair: Pair | null, current: PairView | null | undefined, remaining: number): boolean {
    return Boolean((pair || current) && !pairingIsTerminal(current?.status) && remaining > 0);
}

function secondsRemaining(expires: string | undefined, clock: number): number {
    if (!expires) return 0;
    return Math.max(0, Math.ceil((Date.parse(expires) - clock) / 1000));
}

function usePairingQueries(channel: Channel, userId: string, pair: Pair | null, clock: number) {
    const key = queryKeys.messaging.pair(userId, `current:${channel.provider}`);
    const recovery = useQuery({
        queryKey: key,
        queryFn: ({ signal }) => messagingApi.currentPair(channel.provider, signal),
        enabled: !pair,
        refetchInterval: (query) => {
            const current = query.state.data;
            return current && !pairingIsTerminal(current.status) && Date.parse(current.expires_at) > Date.now()
                ? 3000
                : false;
        },
        refetchIntervalInBackground: false,
        gcTime: 0,
    });
    const status = useQuery({
        queryKey: queryKeys.messaging.pair(userId, pair?.pair_id ?? "none"),
        queryFn: ({ signal }) => messagingApi.pairStatus(pair?.pair_id ?? "", signal),
        enabled: Boolean(pair),
        refetchInterval: (query) => (pairingIsTerminal(query.state.data?.status) ? false : 3000),
        refetchIntervalInBackground: false,
        gcTime: 0,
    });
    const current = pair ? status.data : recovery.data;
    const expires = pair?.expires_at ?? current?.expires_at;
    const remaining = secondsRemaining(expires, clock);
    return { key, recovery, status, current, expires, remaining, active: pairingIsActive(pair, current, remaining) };
}

type PairingQueryState = { error: Error | null; isError: boolean; refetch: () => Promise<unknown> };

function usePairingActions({
    channel,
    pair,
    onPair,
    onDone,
    key,
    recovery,
    status,
    installationId,
    setCopyStatus,
}: {
    channel: Channel;
    pair: Pair | null;
    onPair: (pair: Pair | null) => void;
    onDone: () => Promise<void>;
    key: readonly unknown[];
    recovery: PairingQueryState;
    status: PairingQueryState;
    installationId: string;
    setCopyStatus: (value: string) => void;
}) {
    const client = useQueryClient();
    async function finish() {
        onPair(null);
        setCopyStatus("");
        await client.invalidateQueries({ queryKey: key });
        await onDone();
    }
    const pairing = useMutation({
        gcTime: 0,
        mutationFn: () => messagingApi.pair(channel.provider, installationId || undefined),
        onSuccess: (value) => {
            setCopyStatus("");
            onPair(value);
            pairing.reset();
        },
    });
    const confirm = useMutation({ mutationFn: messagingApi.confirmPair, onSuccess: finish });
    const cancel = useMutation({ mutationFn: messagingApi.cancelPair, onSuccess: finish });
    const errors = [pairing.error, confirm.error, cancel.error, pair ? status.error : null];
    const error = errors.find(Boolean) ?? null;
    return {
        pairing,
        confirm,
        cancel,
        busy: [pairing.isPending, confirm.isPending, cancel.isPending].some(Boolean),
        error,
        retryStatus: () => void (pair ? status.refetch() : recovery.refetch()),
        canRetry: status.isError || recovery.isError,
    };
}

function PairingError({ error, canRetry, retry }: { error: unknown; canRetry: boolean; retry: () => void }) {
    if (!error) return null;
    return (
        <div role="alert" className="grid gap-2">
            <p>{errorText(error)}</p>
            {canRetry && (
                <Button type="button" variant="outline" onClick={retry}>
                    Retry pairing status
                </Button>
            )}
        </div>
    );
}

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
    const [clock, setClock] = useState(0);
    const [copyStatus, setCopyStatus] = useState("");
    const query = usePairingQueries(channel, userId, pair, clock);
    const { current, expires, remaining, active, recovery, status } = query;
    useEffect(() => {
        if (!expires) return;
        const timer = window.setInterval(() => setClock(Date.now()), 1000);
        const initial = window.setTimeout(() => setClock(Date.now()), 0);
        return () => {
            window.clearInterval(timer);
            window.clearTimeout(initial);
        };
    }, [expires]);
    useEffect(() => {
        if (current?.status === "consumed") {
            onPair(null);
            void onDone();
        }
    }, [current?.status, onPair, onDone]);
    const actions = usePairingActions({
        channel,
        pair,
        onPair,
        onDone,
        key: query.key,
        recovery,
        status,
        installationId,
        setCopyStatus,
    });
    const { pairing, confirm, cancel, busy, error, retryStatus, canRetry } = actions;
    const blocked = channel.delivery_allowed === false || !channel.configured;
    const id = pair?.pair_id ?? current?.pair_id;
    async function copy() {
        if (!pair) return;
        try {
            await navigator.clipboard.writeText(pair.command);
            setCopyStatus("Command copied.");
        } catch {
            setCopyStatus("Copy failed. Select and copy the command manually.");
        }
    }
    return (
        <div className="grid gap-3">
            <PairingAvailability blocked={blocked} loading={!pair && recovery.isPending} />
            {active ? (
                <ActivePairing
                    channel={channel}
                    current={current}
                    pair={pair}
                    remaining={remaining}
                    id={id}
                    busy={busy}
                    blocked={blocked}
                    confirm={(pairId) => confirm.mutate(pairId)}
                    cancel={(pairId) => cancel.mutate(pairId)}
                    copyStatus={copyStatus}
                    onCopy={() => void copy()}
                />
            ) : (
                <GeneratePairing
                    channel={channel}
                    expires={expires}
                    current={current}
                    installationId={installationId}
                    busy={busy}
                    blocked={blocked}
                    canGenerate={Boolean(pair) || recovery.isSuccess}
                    setInstallationId={setInstallationId}
                    generate={() => pairing.mutate()}
                />
            )}
            <PairingError error={error} canRetry={canRetry} retry={retryStatus} />
        </div>
    );
}
