import { useMutation } from "@tanstack/react-query";
import { Copy, FlaskConical, RefreshCcw, Trash2 } from "lucide-react";
import { useEffect, useState } from "react";
import { messagingApi, type Installation, type InstallationCredentials } from "@/api/messaging";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { CredentialForm } from "./CredentialForm";
import { credentialsOf, type FormState } from "./installationForm";
import { errorText, PROVIDER_LABELS, safeCode } from "./messagingModel";

type WebhookResult = Awaited<ReturnType<typeof messagingApi.inspectWebhook>>;

function WebhookResultStatus({
    result,
    error,
    label,
}: {
    result?: WebhookResult;
    error: Error | null;
    label: string;
}) {
    if (error) {
        return (
            <p role="alert">
                {label}: {errorText(error)}
            </p>
        );
    }
    if (!result) return null;
    return (
        <div role="status" className="grid gap-1 text-xs text-muted-foreground">
            <p>
                {label}: {safeCode(result.status)}
                {result.error_code ? ` (${safeCode(result.error_code)})` : ""}
            </p>
            {result.callback_url && <p className="break-all">Callback: {result.callback_url}</p>}
            {result.last_event_at && (
                <p>Last authenticated event: {new Date(result.last_event_at).toLocaleString()}</p>
            )}
        </div>
    );
}

function WebhookControls({
    installation,
    refresh,
    disabled,
    onPendingChange,
}: {
    installation: Installation;
    refresh: () => Promise<void>;
    disabled: boolean;
    onPendingChange?: (pending: boolean) => void;
}) {
    const [copyStatus, setCopyStatus] = useState("");
    const configure = useMutation({
        mutationFn: () => messagingApi.configureWebhook(installation.id),
        onSuccess: refresh,
        gcTime: 0,
    });
    const inspect = useMutation({
        mutationFn: () => messagingApi.inspectWebhook(installation.id),
        onSuccess: refresh,
        gcTime: 0,
    });
    const busy = disabled || configure.isPending || inspect.isPending;
    const providerLabel = PROVIDER_LABELS[installation.provider];
    useEffect(() => {
        onPendingChange?.(busy);
        return () => {
            if (busy) onPendingChange?.(false);
        };
    }, [busy, onPendingChange]);
    async function copy() {
        if (!installation.callback_url) return;
        try {
            await navigator.clipboard.writeText(installation.callback_url);
            setCopyStatus("Callback copied.");
        } catch {
            setCopyStatus("Copy failed. Select the callback URL and copy it manually.");
        }
    }
    return (
        <div className="grid gap-2">
            <div className="grid gap-1">
                <span className="text-sm font-medium">Webhook callback</span>
                <p className="break-all text-xs text-muted-foreground">
                    {installation.callback_url ?? "Set the public HTTPS API origin on the server."}
                </p>
                <p className="break-all text-xs text-muted-foreground">Path: {installation.webhook_path}</p>
            </div>
            <p className="text-xs text-muted-foreground">
                Credential health does not confirm webhook delivery. Provisioning is one-time; Meta verification and
                subscription still need to be confirmed in Meta.
            </p>
            {installation.webhook_status === "mismatch" && (
                <p role="status" className="text-xs text-warning-foreground">
                    Webhook mismatch. Provision the callback again or verify the provider webhook settings.
                </p>
            )}
            <div className="flex flex-wrap gap-2">
                <Button
                    type="button"
                    variant="outline"
                    disabled={!installation.callback_url || busy}
                    onClick={() => void copy()}
                >
                    <Copy aria-hidden="true" /> Copy callback
                </Button>
                <Button
                    type="button"
                    variant="outline"
                    disabled={!installation.callback_url || busy}
                    onClick={() => configure.mutate()}
                >
                    {configure.isPending ? "Provisioning…" : `Provision ${providerLabel} webhook`}
                </Button>
                <Button type="button" variant="outline" disabled={busy} onClick={() => inspect.mutate()}>
                    {inspect.isPending ? "Checking…" : "Inspect webhook"}
                </Button>
            </div>
            {copyStatus && <p role="status">{copyStatus}</p>}
            <WebhookResultStatus label="Provision result" result={configure.data} error={configure.error} />
            <WebhookResultStatus label="Webhook inspection" result={inspect.data} error={inspect.error} />
        </div>
    );
}

function CredentialHealth({
    installation,
    refresh,
    disabled,
    onPendingChange,
}: {
    installation: Installation;
    refresh: () => Promise<void>;
    disabled: boolean;
    onPendingChange?: (pending: boolean) => void;
}) {
    const test = useMutation({
        mutationFn: () => messagingApi.testInstallation(installation.id),
        onSuccess: refresh,
        gcTime: 0,
    });
    useEffect(() => {
        onPendingChange?.(test.isPending);
        return () => {
            if (test.isPending) onPendingChange?.(false);
        };
    }, [onPendingChange, test.isPending]);
    const actionable = test.data && !test.data.healthy;
    return (
        <div className="grid gap-2">
            <div className="flex flex-wrap items-center gap-2">
                <Button
                    type="button"
                    variant="outline"
                    disabled={disabled || test.isPending}
                    onClick={() => test.mutate()}
                >
                    <FlaskConical aria-hidden="true" /> {test.isPending ? "Testing…" : "Test credentials"}
                </Button>
                <span className="text-xs text-muted-foreground">
                    Credential test only. Use Inspect webhook for callback status.
                </span>
            </div>
            {test.isSuccess && (
                <p role="status">
                    {test.data.healthy
                        ? "Credential test passed. Provider accepted the stored credentials."
                        : `Credential test failed${
                              test.data.error_code ? `: ${safeCode(test.data.error_code)}` : ""
                          }. Rotate the credentials or verify the provider app settings.`}
                </p>
            )}
            {actionable && installation.status === "active" && (
                <p className="text-xs text-warning-foreground">
                    Action required: rotate this installation after fixing the provider credentials.
                </p>
            )}
            {test.isError && <p role="alert">{errorText(test.error)}</p>}
        </div>
    );
}

function RevokeConfirmation({
    installation,
    refresh,
    onCancel,
    onPendingChange,
}: {
    installation: Installation;
    refresh: () => Promise<void>;
    onCancel: () => void;
    onPendingChange?: (pending: boolean) => void;
}) {
    const revoke = useMutation({
        mutationFn: () => messagingApi.revokeInstallation(installation.id),
        onSuccess: async () => {
            await refresh();
            onCancel();
        },
        gcTime: 0,
    });
    useEffect(() => {
        onPendingChange?.(revoke.isPending);
        return () => {
            if (revoke.isPending) onPendingChange?.(false);
        };
    }, [onPendingChange, revoke.isPending]);
    return (
        <div className="grid gap-2 border-t border-border pt-3">
            <p>
                Revoke the {PROVIDER_LABELS[installation.provider]} installation and cancel its queued messages?
                In-flight deliveries may still complete.
            </p>
            <div className="flex flex-wrap gap-2">
                <Button type="button" variant="destructive" disabled={revoke.isPending} onClick={() => revoke.mutate()}>
                    {revoke.isPending ? "Revoking…" : "Confirm revoke"}
                </Button>
                <Button type="button" variant="ghost" disabled={revoke.isPending} onClick={onCancel}>
                    Cancel
                </Button>
            </div>
            {revoke.isError && <p role="alert">{errorText(revoke.error)}</p>}
        </div>
    );
}

function credentialTestLabel(status: string): string {
    if (status === "healthy") return "Credential test passed";
    if (status === "unhealthy") return "Credential test failed";
    return "Credential test not run";
}

function InstallationSummary({ installation }: { installation: Installation }) {
    const testLabel = credentialTestLabel(installation.health_status);
    return (
        <>
            <div className="flex flex-wrap gap-2">
                <Badge variant={installation.status === "active" ? "success" : "outline"}>
                    {safeCode(installation.status)}
                </Badge>
                <Badge variant={installation.health_status === "healthy" ? "success" : "outline"}>{testLabel}</Badge>
                <Badge variant={installation.webhook_status === "mismatch" ? "warning" : "outline"}>
                    Webhook: {safeCode(installation.webhook_status ?? "unknown")}
                </Badge>
            </div>
            <dl className="grid gap-1 text-xs text-muted-foreground">
                <div className="flex flex-wrap gap-2">
                    <dt>Verified identity</dt>
                    <dd>{installation.remote_account_hint ?? "Not verified yet"}</dd>
                </div>
                <div className="flex flex-wrap gap-2">
                    <dt>Callback</dt>
                    <dd className="break-all">{installation.callback_url ?? "Not provisioned"}</dd>
                </div>
                <div className="flex flex-wrap gap-2">
                    <dt>Generation</dt>
                    <dd>{installation.generation}</dd>
                </div>
            </dl>
            {installation.last_webhook_at && (
                <p className="text-xs text-muted-foreground">
                    Last authenticated event: {new Date(installation.last_webhook_at).toLocaleString()}
                </p>
            )}
            {installation.error_code && <p role="status">{safeCode(installation.error_code)}</p>}
        </>
    );
}

export function InstallationCard({
    installation,
    refresh,
    onBusyChange,
}: {
    installation: Installation;
    refresh: () => Promise<void>;
    onBusyChange?: (busy: boolean) => void;
}) {
    const [mode, setMode] = useState<"rotate" | "revoke" | null>(null);
    const active = installation.status !== "revoked";
    async function rotate(form: FormState) {
        if (form.provider !== installation.provider) {
            throw new Error("Credential form provider mismatch");
        }
        const credentials: InstallationCredentials = credentialsOf(form);
        await messagingApi.rotateInstallation(installation.id, {
            ...credentials,
            expected_generation: installation.generation,
        });
        await refresh();
        setMode(null);
    }
    return (
        <Card variant="outlined">
            <CardHeader>
                <CardTitle as="h4">
                    {installation.label || installation.remote_account_hint || PROVIDER_LABELS[installation.provider]}
                </CardTitle>
            </CardHeader>
            <CardContent className="grid gap-3">
                <InstallationSummary installation={installation} />
                {!active ? (
                    <p role="status" className="text-sm text-muted-foreground">
                        This installation is revoked. No credentials or webhook actions are available. Add a new
                        provider installation to reinstall.
                    </p>
                ) : (
                    <div className="grid gap-3">
                        <WebhookControls
                            installation={installation}
                            refresh={refresh}
                            disabled={mode !== null}
                        />
                        <CredentialHealth
                            installation={installation}
                            refresh={refresh}
                            disabled={mode !== null}
                        />
                        <div className="flex flex-wrap gap-2">
                            <Button
                                type="button"
                                variant="outline"
                                disabled={mode !== null}
                                onClick={() => setMode("rotate")}
                            >
                                <RefreshCcw aria-hidden="true" /> Rotate
                            </Button>
                            <Button
                                type="button"
                                variant="ghost"
                                disabled={mode !== null}
                                onClick={() => setMode("revoke")}
                            >
                                <Trash2 aria-hidden="true" /> Revoke
                            </Button>
                        </div>
                    </div>
                )}
                {mode === "rotate" && (
                    <CredentialForm
                        key={`rotate-${installation.provider}-${installation.id}`}
                        provider={installation.provider}
                        initialLabel={installation.label}
                        rotating
                        onSave={rotate}
                        onCancel={() => setMode(null)}
                        onPendingChange={onBusyChange}
                    />
                )}
                {mode === "revoke" && (
                    <RevokeConfirmation
                        installation={installation}
                        refresh={refresh}
                        onCancel={() => setMode(null)}
                        onPendingChange={onBusyChange}
                    />
                )}
            </CardContent>
        </Card>
    );
}
