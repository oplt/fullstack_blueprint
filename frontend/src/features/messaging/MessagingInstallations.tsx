import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Copy, FlaskConical, KeyRound, RefreshCcw, Trash2 } from "lucide-react";
import { useState } from "react";

import {
    messagingApi,
    type InstallationCredentials,
    type InstallationInput,
    type Provider,
} from "@/api/messaging";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { FormField } from "@/components/ui/form-field";
import { queryKeys } from "@/lib/queryKeys";

import { errorText, PROVIDER_LABELS, safeCode } from "./messagingModel";

type FormState = Record<string, string>;

function emptyForm(provider: Provider): FormState {
    return {
        provider,
        label: "",
        telegram_token: "",
        telegram_webhook_secret: "",
        whatsapp_token: "",
        whatsapp_phone_id: "",
        whatsapp_app_secret: "",
        whatsapp_verify_token: "",
        whatsapp_graph_version: "v21.0",
        whatsapp_display_number: "",
    };
}

function CredentialFields({
    form,
    setForm,
    idPrefix,
}: {
    form: FormState;
    setForm: (form: FormState) => void;
    idPrefix: string;
}) {
    const update = (key: string, value: string) => setForm({ ...form, [key]: value });
    if (form.provider === "telegram") {
        return (
            <>
                <FormField
                    id={`${idPrefix}-telegram-token`}
                    label="Bot token"
                    description="Write-only. Never displayed after saving."
                    type="password"
                    autoComplete="off"
                    value={form.telegram_token}
                    onChange={(event) => update("telegram_token", event.target.value)}
                />
                <FormField
                    id={`${idPrefix}-telegram-secret`}
                    label="Webhook secret"
                    description="Sent as X-Telegram-Bot-Api-Secret-Token. Use a long random value."
                    type="password"
                    autoComplete="off"
                    value={form.telegram_webhook_secret}
                    onChange={(event) => update("telegram_webhook_secret", event.target.value)}
                />
            </>
        );
    }
    return (
        <>
            <FormField
                id={`${idPrefix}-wa-token`}
                label="Access token"
                description="Write-only Meta Cloud API token."
                type="password"
                autoComplete="off"
                value={form.whatsapp_token}
                onChange={(event) => update("whatsapp_token", event.target.value)}
            />
            <FormField
                id={`${idPrefix}-wa-phone`}
                label="Phone number ID"
                value={form.whatsapp_phone_id}
                onChange={(event) => update("whatsapp_phone_id", event.target.value)}
            />
            <FormField
                id={`${idPrefix}-wa-app-secret`}
                label="App secret"
                description="Used to verify X-Hub-Signature-256."
                type="password"
                autoComplete="off"
                value={form.whatsapp_app_secret}
                onChange={(event) => update("whatsapp_app_secret", event.target.value)}
            />
            <FormField
                id={`${idPrefix}-wa-verify`}
                label="Verify token"
                description="Must match the value configured in the Meta app webhook settings."
                type="password"
                autoComplete="off"
                value={form.whatsapp_verify_token}
                onChange={(event) => update("whatsapp_verify_token", event.target.value)}
            />
            <FormField
                id={`${idPrefix}-wa-version`}
                label="Graph API version"
                value={form.whatsapp_graph_version}
                onChange={(event) => update("whatsapp_graph_version", event.target.value)}
            />
            <FormField
                id={`${idPrefix}-wa-display`}
                label="Display number (optional)"
                value={form.whatsapp_display_number}
                onChange={(event) => update("whatsapp_display_number", event.target.value)}
            />
        </>
    );
}

function credentialsOf(form: FormState): InstallationCredentials {
    return {
        telegram_token: form.telegram_token,
        telegram_webhook_secret: form.telegram_webhook_secret,
        whatsapp_token: form.whatsapp_token,
        whatsapp_phone_id: form.whatsapp_phone_id,
        whatsapp_app_secret: form.whatsapp_app_secret,
        whatsapp_verify_token: form.whatsapp_verify_token,
        whatsapp_graph_version: form.whatsapp_graph_version,
        whatsapp_display_number: form.whatsapp_display_number,
    };
}

// eslint-disable-next-line complexity
export function MessagingInstallations() {
    const queryClient = useQueryClient();
    const [form, setForm] = useState<FormState>(() => emptyForm("telegram"));
    const [rotating, setRotating] = useState<string | null>(null);
    const [rotateForm, setRotateForm] = useState<FormState>(() => emptyForm("telegram"));
    const [confirmRevoke, setConfirmRevoke] = useState<string | null>(null);
    const [copied, setCopied] = useState<string | null>(null);

    const installations = useQuery({
        queryKey: queryKeys.messaging.installations,
        queryFn: ({ signal }) => messagingApi.installations(signal),
    });

    async function refresh() {
        await Promise.all([
            queryClient.invalidateQueries({ queryKey: queryKeys.messaging.installations }),
            queryClient.invalidateQueries({ queryKey: queryKeys.messaging.health }),
            queryClient.invalidateQueries({ queryKey: queryKeys.messaging.all }),
        ]);
    }

    const create = useMutation({
        mutationFn: (input: InstallationInput) => messagingApi.createInstallation(input),
        onSuccess: async () => {
            setForm(emptyForm(form.provider as Provider));
            create.reset();
            await refresh();
        },
    });
    const test = useMutation({
        mutationFn: (id: string) => messagingApi.testInstallation(id),
        onSuccess: refresh,
    });
    const rotate = useMutation({
        mutationFn: (input: { id: string; credentials: InstallationCredentials }) =>
            messagingApi.rotateInstallation(input.id, input.credentials),
        onSuccess: async () => {
            setRotating(null);
            setRotateForm(emptyForm("telegram"));
            rotate.reset();
            await refresh();
        },
    });
    const revoke = useMutation({
        mutationFn: (id: string) => messagingApi.revokeInstallation(id),
        onSuccess: async () => {
            setConfirmRevoke(null);
            await refresh();
        },
    });

    function submitCreate() {
        if (create.isPending) return;
        create.mutate({
            provider: form.provider as Provider,
            label: form.label,
            ...credentialsOf(form),
        });
    }

    async function copy(text: string, id: string) {
        await navigator.clipboard.writeText(text);
        setCopied(id);
    }

    const error = create.error || test.error || rotate.error || revoke.error;
    return (
        <div className="grid gap-ui-md">
            <Card>
                <CardHeader>
                    <CardTitle as="h3">
                        <span className="flex items-center gap-ui-sm">
                            <KeyRound /> Provider installations
                        </span>
                    </CardTitle>
                    <CardDescription>
                        Administrator-managed provider credentials. Secrets are encrypted and never returned.
                    </CardDescription>
                </CardHeader>
                <CardContent className="grid gap-ui-sm">
                    {installations.isPending && <p role="status">Loading installations…</p>}
                    {installations.isError && <p role="alert">{errorText(installations.error)}</p>}
                    {installations.data?.length === 0 && <p>No explicit installations yet.</p>}
                    {installations.data?.map((installation) => {
                        const callback = window.location.origin + installation.webhook_path;
                        return (
                            <Card key={installation.id} variant="outlined">
                                <CardHeader>
                                    <CardTitle as="h4">
                                        {PROVIDER_LABELS[installation.provider]} ·{" "}
                                        {installation.label || installation.remote_account_hint || installation.id}
                                    </CardTitle>
                                    <CardDescription>
                                        {installation.remote_account_hint ?? "Unknown remote account"} · generation{" "}
                                        {installation.generation}
                                    </CardDescription>
                                </CardHeader>
                                <CardContent className="grid gap-ui-sm">
                                    <div className="flex flex-wrap items-center gap-ui-xs">
                                        <Badge variant={installation.status === "active" ? "success" : "warning"}>
                                            {installation.status}
                                        </Badge>
                                        <Badge variant="outline">health: {installation.health_status}</Badge>
                                        {installation.error_code && (
                                            <Badge variant="destructive">{safeCode(installation.error_code)}</Badge>
                                        )}
                                    </div>
                                    <p className="break-all ds-muted-caption">Callback: {callback}</p>
                                    <div className="flex flex-wrap gap-ui-sm">
                                        <Button variant="outline" onClick={() => void copy(callback, installation.id)}>
                                            <Copy /> {copied === installation.id ? "Copied" : "Copy callback"}
                                        </Button>
                                        <Button
                                            variant="outline"
                                            disabled={test.isPending}
                                            onClick={() => test.mutate(installation.id)}
                                        >
                                            <FlaskConical /> Test
                                        </Button>
                                        <Button
                                            variant="outline"
                                            onClick={() => {
                                                setRotating(rotating === installation.id ? null : installation.id);
                                                setRotateForm(emptyForm(installation.provider));
                                            }}
                                        >
                                            <RefreshCcw /> Rotate
                                        </Button>
                                        {confirmRevoke === installation.id ? (
                                            <Button
                                                variant="destructive"
                                                disabled={revoke.isPending}
                                                onClick={() => revoke.mutate(installation.id)}
                                            >
                                                Confirm revoke
                                            </Button>
                                        ) : (
                                            <Button
                                                variant="ghost"
                                                onClick={() => setConfirmRevoke(installation.id)}
                                            >
                                                <Trash2 /> Revoke
                                            </Button>
                                        )}
                                    </div>
                                    {rotating === installation.id && (
                                        <form
                                            className="grid gap-ui-sm border-t border-border pt-ui-sm"
                                            onSubmit={(event) => {
                                                event.preventDefault();
                                                rotate.mutate({
                                                    id: installation.id,
                                                    credentials: credentialsOf(rotateForm),
                                                });
                                            }}
                                        >
                                            <CredentialFields
                                                form={rotateForm}
                                                setForm={setRotateForm}
                                                idPrefix={`rotate-${installation.id}`}
                                            />
                                            <Button type="submit" disabled={rotate.isPending}>
                                                Save rotated credentials
                                            </Button>
                                        </form>
                                    )}
                                </CardContent>
                            </Card>
                        );
                    })}
                </CardContent>
            </Card>

            <Card>
                <CardHeader>
                    <CardTitle as="h3">Add provider installation</CardTitle>
                    <CardDescription>
                        Only administrators can add provider credentials. Provider accounts are validated before
                        saving where supported.
                    </CardDescription>
                </CardHeader>
                <CardContent>
                    <form
                        className="grid gap-ui-sm"
                        onSubmit={(event) => {
                            event.preventDefault();
                            submitCreate();
                        }}
                    >
                        <FormField
                            as="select"
                            label="Provider"
                            value={form.provider}
                            onChange={(event) => setForm(emptyForm(event.target.value as Provider))}
                        >
                            <option value="telegram">Telegram</option>
                            <option value="whatsapp">WhatsApp</option>
                        </FormField>
                        <FormField
                            id="installation-label"
                            label="Label (optional)"
                            value={form.label}
                            onChange={(event) => setForm({ ...form, label: event.target.value })}
                        />
                        <CredentialFields form={form} setForm={setForm} idPrefix="create" />
                        <Button type="submit" disabled={create.isPending}>
                            {create.isPending ? "Saving…" : "Add installation"}
                        </Button>
                    </form>
                </CardContent>
            </Card>
            {error && <p role="alert">{errorText(error)}</p>}
        </div>
    );
}
