import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { Copy, Link2 } from "lucide-react";
import { messagingApi, type Channel, type Pair } from "@/api/messaging";
import { Button } from "@/components/ui/button";
import { NativeSelect } from "@/components/ui/native-select";
import { queryKeys } from "@/lib/queryKeys";
import { errorText, PROVIDER_LABELS } from "./messagingModel";

export function PairingPanel({ channel, userId, pair, onPair, onDone }: { channel: Channel; userId: string; pair: Pair | null; onPair: (pair: Pair | null) => void; onDone: () => Promise<void> }) {
    const client = useQueryClient();
    const [installationId, setInstallationId] = useState("");
    const [clock, setClock] = useState(Date.now);
    const [copyStatus, setCopyStatus] = useState("");
    const key = queryKeys.messaging.pair(userId, `current:${channel.provider}`);
    const recovery = useQuery({ queryKey: key, queryFn: ({ signal }) => messagingApi.currentPair(channel.provider, signal), enabled: !pair, refetchInterval: 3000, refetchIntervalInBackground: false, gcTime: 0 });
    const status = useQuery({ queryKey: queryKeys.messaging.pair(userId, pair?.pair_id ?? "none"), queryFn: ({ signal }) => messagingApi.pairStatus(pair?.pair_id ?? "", signal), enabled: Boolean(pair), refetchInterval: (query) => ["consumed", "expired", "cancelled"].includes(query.state.data?.status ?? "") ? false : 3000, refetchIntervalInBackground: false, gcTime: 0 });
    const current = pair ? status.data : recovery.data;
    const expires = pair?.expires_at ?? current?.expires_at;
    const remaining = expires ? Math.max(0, Math.ceil((Date.parse(expires) - clock) / 1000)) : 0;
    const terminal = ["consumed", "expired", "cancelled"].includes(current?.status ?? "");
    const active = Boolean((pair || current) && !terminal && remaining > 0);
    useEffect(() => { if (!expires) return; const timer = window.setInterval(() => setClock(Date.now()), 1000); return () => window.clearInterval(timer); }, [expires]);
    useEffect(() => { if (current?.status === "consumed") { onPair(null); void onDone(); } }, [current?.status, onPair, onDone]);
    const pairing = useMutation({ gcTime: 0, mutationFn: () => messagingApi.pair(channel.provider, installationId || undefined), onSuccess: (value) => { setClock(Date.now()); setCopyStatus(""); onPair(value); pairing.reset(); } });
    async function finish() { onPair(null); setCopyStatus(""); await client.invalidateQueries({ queryKey: key }); await onDone(); }
    const confirm = useMutation({ mutationFn: messagingApi.confirmPair, onSuccess: finish });
    const cancel = useMutation({ mutationFn: messagingApi.cancelPair, onSuccess: finish });
    const busy = pairing.isPending || confirm.isPending || cancel.isPending;
    const blocked = channel.delivery_allowed === false || !channel.configured;
    const id = pair?.pair_id ?? current?.pair_id;
    const error = pairing.error || confirm.error || cancel.error || (pair ? status.error : recovery.error);
    async function copy() { if (!pair) return; try { await navigator.clipboard.writeText(pair.command); setCopyStatus("Command copied."); } catch { setCopyStatus("Copy failed. Select and copy the command manually."); } }
    return (
        <div className="grid gap-3">
            {blocked && <p role="status">Pairing is unavailable under the current configuration or processing policy.</p>}
            {!pair && recovery.isPending && <p role="status">Checking pending pairing…</p>}
            {active ? <>
                <p className="text-sm text-muted-foreground">Pairing expires in {remaining} seconds.</p>
                {current?.status === "pending_confirmation" ? <div className="grid gap-2"><p>Confirm this phone account: {current.remote_name ?? "Unknown name"} {current.remote_address_hint ?? ""}</p><Button type="button" disabled={busy || blocked || !id} onClick={() => id && confirm.mutate(id)}>Confirm link</Button></div> : pair ? <div className="grid gap-2"><p>Open {PROVIDER_LABELS[channel.provider]} and send this exact command to <strong>{pair.destination}</strong>.</p><p className="break-all rounded-md border border-border bg-muted p-3 font-mono text-sm">{pair.command}</p><Button type="button" variant="outline" onClick={() => void copy()}><Copy aria-hidden="true" /> Copy command</Button>{copyStatus && <p role="status">{copyStatus}</p>}<p role="status" className="text-sm text-muted-foreground">Waiting for phone proof. Keep the command private.</p></div> : <p>A pairing is already pending. The secret command is not recoverable. Send the original command, or cancel to generate another.</p>}
                <Button type="button" variant="ghost" disabled={busy || !id} onClick={() => id && cancel.mutate(id)}>Cancel pairing</Button>
            </> : <>
                {expires && <p role="status">{current?.status === "cancelled" ? "Pairing cancelled." : current?.status === "consumed" ? "Phone linked." : "Pairing expired."}</p>}
                {Boolean(channel.installations?.length) && <label className="grid gap-2">Provider account<NativeSelect aria-label="Provider account" value={installationId} onChange={(event) => setInstallationId(event.target.value)}><option value="">Select an account</option>{channel.installations?.map((item) => <option key={item.id} value={item.id}>{item.label}</option>)}</NativeSelect></label>}
                <Button type="button" disabled={busy || blocked || (!pair && !recovery.isSuccess) || ((channel.installations?.length ?? 0) > 1 && !installationId)} onClick={() => pairing.mutate()}><Link2 aria-hidden="true" /> Generate pairing command</Button>
            </>}
            {error && <div role="alert" className="grid gap-2"><p>{errorText(error)}</p>{(status.isError || recovery.isError) && <Button type="button" variant="outline" onClick={() => void (pair ? status.refetch() : recovery.refetch())}>Retry pairing status</Button>}</div>}
        </div>
    );
}
