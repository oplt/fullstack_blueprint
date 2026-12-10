import { useState, type FormEvent } from "react";
import { ChevronDown, ExternalLink, ShieldCheck } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import {
    Dialog,
    DialogContent,
    DialogDescription,
    DialogFooter,
    DialogHeader,
    DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { NativeSelect } from "@/components/ui/native-select";
import { ApiError } from "@/lib/api";
import {
    disableConfiguration,
    deleteConfiguration,
    resetConfiguration,
    saveConfiguration,
    type McpServerConfiguration,
    type McpServerConfigurationWrite,
} from "./api";
import { providerPresets } from "./providerCatalog";
import { McpConfigurationDiscovery } from "./McpConfigurationDiscovery";
import type { ReadToolPolicy } from "@/lib/generated/types";

/* eslint-disable no-unused-vars */
type Props = {
    title: string;
    providerId?: string;
    existing?: McpServerConfiguration;
    enabled: boolean;
    onClose: () => void;
    onSaved: (name: string) => Promise<void>;
};
/* eslint-enable no-unused-vars */

function splitList(value: string) {
    return [
        ...new Set(
            value
                .split(/[\n,]/)
                .map((part) => part.trim())
                .filter(Boolean),
        ),
    ];
}

function message(cause: unknown) {
    if (cause instanceof ApiError && cause.status === 409)
        return "Configuration changed in another session. Close, refresh and review it again.";
    if (cause instanceof ApiError && cause.status === 422)
        return "Check the endpoint, hostname allowlist and tool names. Only approved HTTPS endpoints are supported.";
    if (cause instanceof ApiError && cause.status === 403) return "Administrator authorization is required.";
    return "The configuration could not be saved. Check the backend configuration and try again.";
}

// This dialog keeps a revision-bound draft and its submission lifecycle together.
// eslint-disable-next-line complexity
export function McpConfigurationDialog({ title, providerId, existing, enabled, onClose, onSaved }: Props) {
    const preset = providerPresets[providerId ?? "custom"] ?? providerPresets.custom;
    const [name, setName] = useState(existing?.name ?? preset.name);
    const [displayName, setDisplayName] = useState(existing?.display_name ?? title);
    const [endpoint, setEndpoint] = useState(existing?.endpoint ?? preset.endpoint);
    const [description, setDescription] = useState(existing?.description ?? "");
    const [auth, setAuth] = useState<"bearer" | "none">(existing?.auth ?? "bearer");
    const [tools, setTools] = useState(existing?.read_only_tools?.join("\n") ?? preset.tools.join("\n"));
    const [policies, setPolicies] = useState<Record<string, ReadToolPolicy>>(existing?.read_tool_policies ?? {});
    const [policyTool, setPolicyTool] = useState("");
    const [capabilities, setCapabilities] = useState(existing?.capabilities?.join(", ") ?? "");
    const [setupUrl, setSetupUrl] = useState(existing?.setup_url ?? preset.setupUrl);
    const [active, setActive] = useState(existing?.enabled ?? true);
    const [pending, setPending] = useState(false);
    const [error, setError] = useState<string | null>(null);
    const [showManagement, setShowManagement] = useState(false);
    const [managementAction, setManagementAction] = useState<"disable" | "delete" | "reset" | null>(null);

    async function submit(event: FormEvent<HTMLFormElement>) {
        event.preventDefault();
        if (pending || !enabled) return;
        setPending(true);
        setError(null);
        const reviewedNames = splitList(tools);
        const readPolicies = Object.fromEntries(
            Object.entries(policies).filter(([tool]) => reviewedNames.includes(tool)),
        );
        const payload: McpServerConfigurationWrite = {
            endpoint: endpoint.trim(),
            display_name: displayName.trim(),
            description: description.trim(),
            auth,
            transport: "streamable_http",
            enabled: active,
            read_only_tools: reviewedNames,
            ...(Object.keys(readPolicies).length ? { read_tool_policies: readPolicies } : {}),
            capabilities: splitList(capabilities),
            setup_url: setupUrl.trim() || null,
            expected_revision: existing?.revision ?? null,
        };
        try {
            const result = await saveConfiguration(name.trim(), payload);
            if (result) await onSaved(result.name);
        } catch (cause) {
            setError(message(cause));
        } finally {
            setPending(false);
        }
    }

    async function handleManagementAction(action: "disable" | "delete" | "reset") {
        if (pending) return;
        setPending(true);
        setError(null);
        setManagementAction(action);
        try {
            const revision = existing?.revision ?? null;
            let resultName = name.trim();
            if (action === "disable") {
                const result = await disableConfiguration(name.trim(), revision);
                resultName = result.name;
            } else if (action === "delete") {
                await deleteConfiguration(name.trim(), revision);
            } else {
                await resetConfiguration(name.trim(), revision);
            }
            await onSaved(resultName);
            setShowManagement(false);
            setManagementAction(null);
        } catch (cause) {
            if (cause instanceof ApiError && cause.status === 409) {
                setError("Configuration changed in another session. Close, refresh and review it again.");
            } else {
                setError("The management operation could not be completed. Check the configuration and try again.");
            }
        } finally {
            setPending(false);
            setManagementAction(null);
        }
    }

    return (
        <Dialog
            open
            onOpenChange={(open) => {
                if (!open && !pending) onClose();
            }}
        >
            <DialogContent className="sm:max-w-2xl">
                <DialogHeader>
                    <DialogTitle>Configure {title}</DialogTitle>
                    <DialogDescription>
                        Administrator settings · saved in PostgreSQL, separate from personal credentials.
                    </DialogDescription>
                </DialogHeader>
                {!enabled && (
                    <p role="status" className="rounded-md border border-warning bg-warning-soft p-3 text-sm">
                        MCP is disabled at deployment level. Enable AI, integrations and MCP and configure the
                        encryption key before saving.
                    </p>
                )}
                <form onSubmit={submit} className="flex min-w-0 flex-col gap-3">
                    <fieldset disabled={pending || !enabled} className="flex min-w-0 flex-col gap-3">
                        <div className="grid gap-3 sm:grid-cols-2">
                            <div className="grid gap-1">
                                <Label htmlFor="mcp-config-name">Server identifier</Label>
                                <Input
                                    id="mcp-config-name"
                                    required
                                    pattern="[a-zA-Z0-9_\-]{1,80}"
                                    maxLength={80}
                                    readOnly={Boolean(existing)}
                                    value={name}
                                    onChange={(e) => setName(e.target.value)}
                                />
                            </div>
                            <div className="grid gap-1">
                                <Label htmlFor="mcp-config-title">Display name</Label>
                                <Input
                                    id="mcp-config-title"
                                    required
                                    maxLength={120}
                                    value={displayName}
                                    onChange={(e) => setDisplayName(e.target.value)}
                                />
                            </div>
                        </div>
                        <div className="grid gap-1">
                            <Label htmlFor="mcp-config-endpoint">MCP server endpoint</Label>
                            <Input
                                id="mcp-config-endpoint"
                                type="url"
                                required
                                maxLength={2048}
                                value={endpoint}
                                onChange={(e) => setEndpoint(e.target.value)}
                                placeholder="https://mcp.example.com/mcp"
                            />
                            <p className="text-xs text-muted-foreground">
                                The hostname must be in AI_MCP_ALLOWED_HOSTS. No local or private endpoints.
                            </p>
                        </div>
                        <div className="grid gap-1">
                            <Label htmlFor="mcp-config-auth">Authentication</Label>
                            <NativeSelect
                                id="mcp-config-auth"
                                value={auth}
                                onChange={(e) => setAuth(e.target.value === "none" ? "none" : "bearer")}
                            >
                                <option value="bearer">Bearer / manually obtained OAuth access token</option>
                                <option value="none">No authentication</option>
                            </NativeSelect>
                            <p className="text-xs text-muted-foreground">{preset.credentialHelp}</p>
                            {preset.setupUrl && (
                                <a
                                    className="content-link inline-flex items-center gap-1 text-xs"
                                    href={preset.setupUrl}
                                    target="_blank"
                                    rel="noreferrer"
                                >
                                    Provider setup <ExternalLink aria-hidden="true" className="size-3" />
                                </a>
                            )}
                        </div>
                        <McpConfigurationDiscovery
                            key={`${endpoint}:${auth}`}
                            endpoint={endpoint.trim()}
                            auth={auth}
                            onSelect={(name) => setTools((previous) => splitList(`${previous}\n${name}`).join("\n"))}
                        />
                        <div className="grid gap-1">
                            <Label htmlFor="mcp-config-tools">Administrator-approved read-only tool names</Label>
                            <Textarea
                                id="mcp-config-tools"
                                className="min-h-24"
                                value={tools}
                                onChange={(e) => setTools(e.target.value)}
                                maxLength={5200}
                                placeholder="One exact tool name per line"
                            />
                            <p className="text-xs text-muted-foreground">
                                Review the remote tool descriptions and names before enabling. An empty list authorizes
                                no tools. The user must also approve individual discovered tools.
                            </p>
                        </div>
                        <details className="rounded-md border border-border p-3">
                            <summary className="cursor-pointer text-sm font-medium">Read tool policy</summary>
                            <div className="mt-3 grid gap-2">
                                <Label htmlFor="mcp-policy-tool">Tool to configure</Label>
                                <NativeSelect
                                    id="mcp-policy-tool"
                                    value={policyTool}
                                    onChange={(event) => setPolicyTool(event.target.value)}
                                >
                                    <option value="">Select a tool</option>
                                    {splitList(tools).map((tool) => (
                                        <option key={tool}>{tool}</option>
                                    ))}
                                </NativeSelect>
                                {policyTool && splitList(tools).includes(policyTool) && (
                                    <ToolPolicyFields
                                        key={policyTool}
                                        policy={policies[policyTool] ?? {}}
                                        onChange={(policy) =>
                                            setPolicies((current) => ({ ...current, [policyTool]: policy }))
                                        }
                                    />
                                )}
                            </div>
                        </details>
                        <details className="rounded-md border border-border p-3">
                            <summary className="cursor-pointer text-sm font-medium">
                                Advanced configuration <ChevronDown aria-hidden="true" className="inline size-3" />
                            </summary>
                            <div className="mt-3 grid gap-3">
                                <div className="grid gap-1">
                                    <Label htmlFor="mcp-config-transport">Transport</Label>
                                    <Input id="mcp-config-transport" value="Streamable HTTP" readOnly />
                                </div>
                                <div className="grid gap-1">
                                    <Label htmlFor="mcp-config-description">Description</Label>
                                    <Input
                                        id="mcp-config-description"
                                        maxLength={500}
                                        value={description}
                                        onChange={(e) => setDescription(e.target.value)}
                                    />
                                </div>
                                <div className="grid gap-1">
                                    <Label htmlFor="mcp-config-capabilities">Capabilities (comma-separated)</Label>
                                    <Input
                                        id="mcp-config-capabilities"
                                        value={capabilities}
                                        onChange={(e) => setCapabilities(e.target.value)}
                                        maxLength={1000}
                                    />
                                </div>
                                <div className="grid gap-1">
                                    <Label htmlFor="mcp-config-setup">Documentation URL</Label>
                                    <Input
                                        id="mcp-config-setup"
                                        type="url"
                                        value={setupUrl}
                                        onChange={(e) => setSetupUrl(e.target.value)}
                                        maxLength={2048}
                                    />
                                </div>
                                <p className="text-xs text-muted-foreground">
                                    Network timeouts and response limits remain deployment-wide security controls.
                                </p>
                            </div>
                        </details>
                        <label className="flex items-center gap-2 text-sm">
                            <Checkbox
                                disabled={pending || !enabled}
                                checked={active}
                                onCheckedChange={(checked) => setActive(checked === true)}
                            />{" "}
                            Enable this server
                        </label>
                    </fieldset>
                    <div className="flex items-start gap-2 rounded-md border border-border p-3 text-xs text-muted-foreground">
                        <ShieldCheck aria-hidden="true" className="size-4 shrink-0 text-success" />
                        <p>
                            Saving security changes invalidates existing connections to this server. Users must
                            disconnect, reconnect and approve tools again. Saving does not establish a connection.
                        </p>
                    </div>
                    {error && (
                        <p role="alert" className="text-sm text-destructive">
                            {error}
                        </p>
                    )}
                    {showManagement && (
                        <div className="rounded-md border border-border p-4 text-xs text-muted-foreground">
                            <p>
                                {managementAction === "disable"
                                    ? "Disabling this server will invalidate existing connections."
                                    : managementAction === "delete"
                                      ? "Deleting this server will remove all configuration and audit records."
                                      : "Resetting this server will restore the environment configuration and invalidate existing connections."}
                            </p>
                            <p>Expected revision: {existing?.revision ?? "latest"}</p>
                            <div className="flex gap-2 mt-3">
                                <Button type="button" variant="outline" onClick={() => setShowManagement(false)}>
                                    Cancel
                                </Button>
                                <Button
                                    type="button"
                                    variant="destructive"
                                    onClick={() => {
                                        if (managementAction) void handleManagementAction(managementAction);
                                    }}
                                    disabled={pending || !managementAction}
                                >
                                    {pending
                                        ? "Processing…"
                                        : managementAction === "disable"
                                          ? "Disable"
                                          : managementAction === "delete"
                                            ? "Delete"
                                            : "Reset"}
                                </Button>
                            </div>
                        </div>
                    )}
                    <DialogFooter>
                        <Button type="button" variant="outline" disabled={pending} onClick={onClose}>
                            Cancel
                        </Button>
                        <Button type="submit" disabled={pending || !enabled}>
                            {pending ? "Saving…" : "Save configuration"}
                        </Button>
                    </DialogFooter>
                </form>
            </DialogContent>
        </Dialog>
    );
}

/* eslint-disable no-unused-vars */
function ToolPolicyFields({ policy, onChange }: { policy: ReadToolPolicy; onChange: (value: ReadToolPolicy) => void }) {
    const [scopes, setScopes] = useState(policy.required_scopes?.join(", ") ?? "");
    /* eslint-enable no-unused-vars */
    return (
        <div className="grid gap-2">
            <label className="flex items-center gap-2">
                <Checkbox
                    checked={policy.enabled ?? true}
                    onCheckedChange={(checked) => onChange({ ...policy, enabled: checked === true })}
                />
                Allow this read tool
            </label>
            <Label htmlFor="mcp-policy-scopes">Required provider scopes</Label>
            <Input
                id="mcp-policy-scopes"
                value={scopes}
                onChange={(event) => {
                    setScopes(event.target.value);
                    onChange({ ...policy, required_scopes: splitList(event.target.value) });
                }}
            />
            <Label htmlFor="mcp-policy-timeout">Timeout in seconds</Label>
            <Input
                id="mcp-policy-timeout"
                type="number"
                min={0.1}
                max={300}
                step={0.1}
                value={policy.timeout_seconds ?? ""}
                onChange={(event) =>
                    onChange({
                        ...policy,
                        timeout_seconds: event.target.valueAsNumber ? event.target.valueAsNumber : null,
                    })
                }
            />
            <p className="text-xs text-muted-foreground">
                Personal accounts only. Scopes require a verified account grant.
            </p>
        </div>
    );
}
