import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Copy, FlaskConical, KeyRound, RefreshCcw, Trash2 } from "lucide-react";
import { useState } from "react";

import {
    messagingApi,
    type Installation,
    type InstallationCredentials,
    type InstallationInput,
    type Provider,
} from "@/api/messaging";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { FormField } from "@/components/ui/form-field";
import { queryKeys } from "@/lib/queryKeys";

import { CredentialFields } from "./CredentialFields";
import { errorText, PROVIDER_LABELS, safeCode } from "./messagingModel";

import { credentialsOf, emptyForm, type FormState } from "./installationForm";

function InstallationHeading({ installation }: { installation: Installation }) {
    return (
        <CardHeader>
            <CardTitle as="h4">
                {PROVIDER_LABELS[installation.provider]} ·{" "}
                {installation.label || installation.remote_account_hint || installation.id}
            </CardTitle>
            <CardDescription>
                {installation.remote_account_hint ?? "Unknown remote account"} · generation {installation.generation}
            </CardDescription>
        </CardHeader>
    );
}

// eslint-disable-next-line complexity
export function MessagingInstallations() {
    const queryClient = useQueryClient();
    const [form, setForm] = useState<FormState>(() => emptyForm("telegram"));
    const [rotating, setRotating] = useState<string | null>(null);
    const [rotateForm, setRotateForm] = useState<FormState>(() => emptyForm("telegram"));
    const [confirmRevoke, setConfirmRevoke] = useState<string | null>(null);
    const [credentialError, setCredentialError] = useState("");
    const [copyError, setCopyError] = useState("");
    const [rotationConfirmed, setRotationConfirmed] = useState(false);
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
        gcTime: 0,
        onMutate: () => setCredentialError(""),
        onError: (error) => {
            setCredentialError(errorText(error));
            setForm(emptyForm(form.provider as Provider));
            create.reset();
        },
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
        gcTime: 0,
        onMutate: () => setCredentialError(""),
        onError: (error) => {
            setCredentialError(errorText(error));
            setRotateForm(emptyForm("telegram"));
            rotate.reset();
        },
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
        try {
            await navigator.clipboard.writeText(text);
            setCopied(id);
            setCopyError("");
        } catch {
            setCopyError("Copy failed. Select and copy the callback URL above.");
        }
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
                        const callback = installation.callback_url ?? "";
                        return (
                            <Card key={installation.id} variant="outlined">
                                <InstallationHeading installation={installation} />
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
                                    <p className="break-all ds-muted-caption">
                                        Callback: {callback || "Configure the public HTTPS API origin on the server."}
                                    </p>
                                    <div className="flex flex-wrap gap-ui-sm">
                                        <Button
                                            variant="outline"
                                            disabled={!callback}
                                            onClick={() => void copy(callback, installation.id)}
                                        >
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
                                                setRotationConfirmed(false);
                                                rotate.reset();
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
                                            <Button variant="ghost" onClick={() => setConfirmRevoke(installation.id)}>
                                                <Trash2 /> Revoke
                                            </Button>
                                        )}
                                    </div>
                                    {rotating === installation.id && (
                                        <form
                                            className="grid gap-ui-sm border-t border-border pt-ui-sm"
                                            onSubmit={(event) => {
                                                event.preventDefault();
                                                if (!rotationConfirmed) return;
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
                                            <label className="flex gap-ui-xs">
                                                <Checkbox
                                                    checked={rotationConfirmed}
                                                    onCheckedChange={(value) => setRotationConfirmed(Boolean(value))}
                                                />
                                                I understand rotation requires linked accounts to pair again.
                                            </label>
                                            <Button type="submit" disabled={rotate.isPending || !rotationConfirmed}>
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
                        Only administrators can add provider credentials. Provider accounts are validated before saving
                        where supported.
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
            {credentialError && <p role="alert">{credentialError}</p>}
            {copyError && <p role="alert">{copyError}</p>}
            {error && <p role="alert">{errorText(error)}</p>}
        </div>
    );
}
