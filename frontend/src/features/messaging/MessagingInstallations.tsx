import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Copy, FlaskConical, RefreshCcw, Trash2 } from "lucide-react";
import { useState } from "react";
import { messagingApi, type Installation, type InstallationCredentials, type InstallationInput, type Provider } from "@/api/messaging";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import { FormField } from "@/components/ui/form-field";
import { queryKeys } from "@/lib/queryKeys";
import { CredentialFields } from "./CredentialFields";
import { credentialsOf, emptyForm, type FormState } from "./installationForm";
import { errorText, PROVIDER_LABELS, safeCode } from "./messagingModel";

function CredentialForm({ provider, initialLabel = "", rotating = false, onSave, onCancel }: { provider: Provider; initialLabel?: string; rotating?: boolean; onSave: (form: FormState) => Promise<unknown>; onCancel: () => void }) {
    const [form, setForm] = useState<FormState>(() => ({ ...emptyForm(provider), label: initialLabel }));
    const [confirmed, setConfirmed] = useState(false);
    const [error, setError] = useState("");
    const save = useMutation({
        gcTime: 0,
        mutationFn: onSave,
        onSuccess: () => { setForm(emptyForm(provider)); save.reset(); onCancel(); },
        onError: (cause) => { setError(errorText(cause)); setForm(emptyForm(provider)); save.reset(); },
    });
    const required = provider === "telegram" ? ["telegram_token", "telegram_webhook_secret"] : ["whatsapp_token", "whatsapp_phone_id", "whatsapp_app_secret", "whatsapp_verify_token", "whatsapp_graph_version", "whatsapp_display_number"];
    const valid = required.every((key) => form[key]?.trim());
    return (
        <form className="grid gap-3" onSubmit={(event) => { event.preventDefault(); if (!save.isPending && valid && (!rotating || confirmed)) { setError(""); save.mutate(form); } }}>
            <fieldset disabled={save.isPending} className="grid min-w-0 gap-3">
                {!rotating && <FormField id={`label-${provider}`} label="Label (optional)" value={form.label} onChange={(event) => setForm({ ...form, label: event.target.value })} />}
                <p className="text-sm text-muted-foreground">{provider === "telegram" ? "Create the bot with BotFather. Choose a long webhook secret and use the same value when registering the webhook." : "Use the Meta WhatsApp Business phone number ID, full international display number, access token, app secret and the verify token configured in Meta."}</p>
                <CredentialFields form={form} setForm={setForm} idPrefix={`${rotating ? "rotate" : "create"}-${provider}`} />
                {rotating && <label className="flex items-start gap-2"><Checkbox checked={confirmed} onCheckedChange={(value) => setConfirmed(Boolean(value))} />I understand that existing phone links must be paired again.</label>}
            </fieldset>
            {error && <p role="alert">{error}</p>}
            <div className="flex flex-wrap gap-2"><Button type="submit" disabled={save.isPending || !valid || (rotating && !confirmed)}>{save.isPending ? "Saving…" : rotating ? "Save rotated credentials" : "Add installation"}</Button><Button type="button" variant="ghost" disabled={save.isPending} onClick={onCancel}>Cancel</Button></div>
        </form>
    );
}

function InstallationCard({ installation, refresh }: { installation: Installation; refresh: () => Promise<void> }) {
    const [mode, setMode] = useState<"rotate" | "revoke" | null>(null);
    const [copyStatus, setCopyStatus] = useState("");
    const test = useMutation({ mutationFn: () => messagingApi.testInstallation(installation.id), onSuccess: refresh });
    const revoke = useMutation({ mutationFn: () => messagingApi.revokeInstallation(installation.id), onSuccess: async () => { setMode(null); await refresh(); } });
    const active = installation.status !== "revoked";
    const busy = test.isPending || revoke.isPending;
    async function copy() {
        if (!installation.callback_url) return;
        try { await navigator.clipboard.writeText(installation.callback_url); setCopyStatus("Callback copied."); }
        catch { setCopyStatus("Copy failed. Select the callback URL and copy it manually."); }
    }
    async function rotate(form: FormState) {
        const credentials: InstallationCredentials = credentialsOf(form);
        await messagingApi.rotateInstallation(installation.id, { ...credentials, expected_generation: installation.generation });
        await refresh();
    }
    return (
        <Card variant="outlined">
            <CardHeader><CardTitle as="h4">{installation.label || installation.remote_account_hint || PROVIDER_LABELS[installation.provider]}</CardTitle></CardHeader>
            <CardContent className="grid gap-3">
                <div className="flex flex-wrap gap-2"><Badge variant={installation.status === "active" ? "success" : "outline"}>{safeCode(installation.status)}</Badge><Badge variant="outline">Health: {installation.health_status}</Badge></div>
                <p className="text-sm text-muted-foreground">{installation.remote_account_hint ?? "Remote identity unavailable"} · Generation {installation.generation}</p>
                {installation.error_code && <p role="status">{safeCode(installation.error_code)}</p>}
                {active && <><div className="grid gap-1"><span className="text-sm font-medium">Webhook callback</span><p className="break-all text-xs text-muted-foreground">{installation.callback_url ?? "Set the public HTTPS API origin on the server."}</p></div>
                    <p className="text-xs text-muted-foreground">A credential health test does not confirm webhook delivery. Register the callback with the provider and complete a real phone pairing.</p>
                    <div className="flex flex-wrap gap-2">
                        <Button type="button" variant="outline" disabled={!installation.callback_url || busy} onClick={() => void copy()}><Copy aria-hidden="true" /> Copy callback</Button>
                        <Button type="button" variant="outline" disabled={busy || mode !== null} onClick={() => test.mutate()}><FlaskConical aria-hidden="true" /> {test.isPending ? "Testing…" : "Test credentials"}</Button>
                        <Button type="button" variant="outline" disabled={busy || mode !== null} onClick={() => setMode("rotate")}><RefreshCcw aria-hidden="true" /> Rotate</Button>
                        <Button type="button" variant="ghost" disabled={busy || mode !== null} onClick={() => setMode("revoke")}><Trash2 aria-hidden="true" /> Revoke</Button>
                    </div>
                </>}
                {copyStatus && <p role="status">{copyStatus}</p>}
                {test.isSuccess && <p role="status">{test.data.healthy ? "Credentials verified." : "Credential test failed."}</p>}
                {test.isError && <p role="alert">{errorText(test.error)}</p>}
                {mode === "rotate" && <CredentialForm provider={installation.provider} rotating onSave={rotate} onCancel={() => setMode(null)} />}
                {mode === "revoke" && <div className="grid gap-2"><p>Revoke this provider installation and cancel its queued messages? In-flight deliveries may still complete.</p><div className="flex flex-wrap gap-2"><Button type="button" variant="destructive" disabled={busy} onClick={() => revoke.mutate()}>Confirm revoke</Button><Button type="button" variant="ghost" disabled={busy} onClick={() => setMode(null)}>Cancel</Button></div>{revoke.isError && <p role="alert">{errorText(revoke.error)}</p>}</div>}
            </CardContent>
        </Card>
    );
}

export function MessagingInstallations({ provider, userId }: { provider: Provider; userId: string }) {
    const client = useQueryClient();
    const [creating, setCreating] = useState(false);
    const query = useQuery({ queryKey: [...queryKeys.messaging.installations, userId], queryFn: ({ signal }) => messagingApi.installations(signal) });
    async function refresh() { await client.invalidateQueries({ queryKey: queryKeys.messaging.all }); }
    async function create(form: FormState) {
        const input: InstallationInput = { provider, label: form.label, ...credentialsOf(form) };
        await messagingApi.createInstallation(input);
        await refresh();
    }
    const items = query.data?.filter((item) => item.provider === provider) ?? [];
    return (
        <div className="grid min-w-0 gap-3">
            {query.isPending && <p role="status">Loading installations…</p>}
            {query.isError && <div role="alert"><p>{errorText(query.error)}</p><Button type="button" variant="outline" onClick={() => void query.refetch()}>Retry</Button></div>}
            {query.isSuccess && items.length === 0 && <p className="text-sm text-muted-foreground">No explicit installation. Environment-managed credentials may still be configured.</p>}
            {items.map((installation) => <InstallationCard key={installation.id} installation={installation} refresh={refresh} />)}
            {query.isSuccess && (creating ? <CredentialForm provider={provider} onSave={create} onCancel={() => setCreating(false)} /> : <Button type="button" onClick={() => setCreating(true)}>Add provider installation</Button>)}
        </div>
    );
}
