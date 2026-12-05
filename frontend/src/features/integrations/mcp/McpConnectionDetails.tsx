import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { CheckCircle2, FlaskConical, RefreshCw, Settings2, Unplug } from "lucide-react";
import {
    AlertDialog,
    AlertDialogClose,
    AlertDialogContent,
    AlertDialogDescription,
    AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { ApiError } from "@/lib/api";
import { discover, disconnect, setConsent, testConnection, type McpConnection, type McpServer } from "./api";
import { McpActivityLog } from "./McpActivityLog";
import { McpConnectionDialog } from "./McpConnectionDialog";

type Props = { owner: string; connection: McpConnection; server?: McpServer; onChanged: () => Promise<void> };

function sameIds(left: readonly string[], right: readonly string[]) {
    const a = new Set(left),
        b = new Set(right);
    return a.size === b.size && [...a].every((id) => b.has(id));
}

function statusLabel(connection: McpConnection): {
    label: string;
    variant: "success" | "warning" | "destructive" | "outline";
} {
    if (!connection.available || connection.error_code === "auth_required")
        return { label: "Reconnect required", variant: "warning" };
    if (connection.error_code === "stale_catalog")
        return { label: "Catalog review required", variant: "warning" };
    if (connection.error_code === "forbidden")
        return { label: "Access denied", variant: "destructive" };
    if (connection.error_code === "rate_limited")
        return { label: "Temporarily busy", variant: "warning" };
    if (connection.error_code === "timeout")
        return { label: "Check timed out", variant: "warning" };
    if (connection.error_code === "protocol_error")
        return { label: "Protocol incompatible", variant: "destructive" };
    if (connection.status === "connected") return { label: "Healthy", variant: "success" };
    if (connection.status === "unhealthy") return { label: "Needs attention", variant: "destructive" };
    return { label: connection.status, variant: "outline" };
}

function safeError(error: unknown): string {
    if (error instanceof ApiError && error.status === 409)
        return "This connection changed in another tab. Refresh and review the tools again.";
    if (error instanceof ApiError && error.status === 429)
        return "The provider is busy. Retry shortly.";
    if (error instanceof ApiError && error.status === 503)
        return "MCP transport is temporarily unavailable.";
    if (error instanceof ApiError && error.status === 403)
        return "The provider denied this account or resource.";
    return "The action could not be completed. Review the connection and try again.";
}

// Connection actions and consent are intentionally kept in one accessible review surface.
// eslint-disable-next-line complexity
export function McpConnectionDetails({ owner, connection, server, onChanged }: Props) {
    const [activity, setActivity] = useState(false);
    const [confirm, setConfirm] = useState(false);
    const [rotate, setRotate] = useState(false);
    const [draftState, setDraftState] = useState<{ ids: string[]; generation: number } | null>(null);
    const [error, setError] = useState<string | null>(null);
    const state = statusLabel(connection);
    const approvedIds = connection.tools.filter((tool) => tool.approved).map((tool) => tool.id);
    const executableIds = connection.tools
        .filter((tool) => tool.approved && tool.executable)
        .map((tool) => tool.id);
    const draft = draftState?.ids ?? approvedIds;
    const dirty = !sameIds(draft, approvedIds);
    const conflict = dirty && draftState !== null && draftState.generation !== connection.generation;

    const toolDisabled = (tool: (typeof connection.tools)[number]) =>
        action.isPending || !connection.available || (!draft.includes(tool.id) && !tool.executable);

    const action = useMutation({
        mutationFn: async (kind: "test" | "discover" | "disconnect" | "consent") => {
            if (kind === "test") return testConnection(connection.id);
            if (kind === "discover") return discover(connection.id);
            if (kind === "disconnect") return disconnect(connection.id);
            const reviewedGeneration = draftState?.generation ?? connection.generation;
            if (reviewedGeneration !== connection.generation)
                throw new Error("Review the changed tool catalog before saving");
            return setConsent(connection.id, draft, reviewedGeneration);
        },
        onSuccess: (_result, kind) => {
            setError(null);
            setConfirm(false);
            if (kind === "consent") setDraftState(null);
        },
        onError: (cause) => setError(safeError(cause)),
        onSettled: onChanged,
    });

    function toggleTool(id: string, checked: boolean) {
        const tool = connection.tools.find((item) => item.id === id);
        if (checked && tool && !tool.executable) return; // cannot newly approve a scope-ineligible tool
        const ids = checked ? [...new Set([...draft, id])] : draft.filter((value) => value !== id);
        setDraftState({
            ids,
            generation: dirty ? (draftState?.generation ?? connection.generation) : connection.generation,
        });
    }

    return (
        <article className="flex flex-col gap-4 rounded-lg border border-border bg-card p-4">
            <div className="flex flex-wrap items-start justify-between gap-3">
                <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-2">
                        <h3 className="text-heading-md">{server?.display_name ?? connection.server_name}</h3>
                        <Badge variant={state.variant}>{state.label}</Badge>
                    </div>
                    <p className="mt-1 text-xs/4 text-muted-foreground">
                        {executableIds.length} of {connection.tools.length} discovered tools approved ·{" "}
                        {connection.server_name}
                    </p>
                </div>
                <span className="text-xs/4 text-muted-foreground">
                    {connection.last_checked_at
                        ? `Checked ${new Date(connection.last_checked_at).toLocaleString()}`
                        : "Not checked"}
                </span>
            </div>
            {!connection.available && (
                <p role="alert" className="rounded-md border border-warning/40 bg-warning/10 p-3 text-xs/4">
                    The administrator changed this server. Reconnect before using it.
                </p>
            )}
            {connection.error_code && (
                <p role="alert" className="text-xs/4 text-destructive">
                    Last check: {connection.error_code.replaceAll("_", " ")}.
                </p>
            )}
            <div className="flex flex-wrap gap-2">
                <Button
                    type="button"
                    variant="outline"
                    disabled={action.isPending || !connection.available}
                    onClick={() => action.mutate("test")}
                >
                    <FlaskConical /> Test connection
                </Button>
                <Button
                    type="button"
                    variant="outline"
                    disabled={action.isPending || !connection.available}
                    onClick={() => action.mutate("discover")}
                >
                    <RefreshCw /> Refresh tools
                </Button>
                {server && connection.available && (
                    <Button type="button" variant="outline" disabled={action.isPending} onClick={() => setRotate(true)}>
                        <Settings2 /> Edit credentials
                    </Button>
                )}
                <Button
                    type="button"
                    variant="outline"
                    disabled={action.isPending}
                    onClick={() => setActivity((visible) => !visible)}
                >
                    {activity ? "Hide activity" : "Activity"}
                </Button>
                <Button
                    type="button"
                    variant="destructive"
                    disabled={action.isPending}
                    onClick={() => setConfirm(true)}
                >
                    <Unplug /> Disconnect
                </Button>
            </div>
            {action.isPending && (
                <p role="status" aria-live="polite">
                    Working…
                </p>
            )}
            {error && (
                <p role="alert" className="text-xs/4 text-destructive">
                    {error}
                </p>
            )}
            {conflict && (
                <div role="alert" className="grid gap-2">
                    <p>Review your draft against the latest catalog before saving approvals.</p>
                    <Button variant="outline" onClick={() => setDraftState(null)}>
                        Use server approvals
                    </Button>
                    <Button
                        variant="outline"
                        onClick={() =>
                            setDraftState({
                                generation: connection.generation,
                                ids: draft.filter((id) => connection.tools.some((tool) => tool.id === id)),
                            })
                        }
                    >
                        Review my draft
                    </Button>
                </div>
            )}
            <section aria-labelledby={`mcp-tools-${connection.id}`} className="flex flex-col gap-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                        <h4 id={`mcp-tools-${connection.id}`} className="text-heading-sm">
                            Review tools
                        </h4>
                        <p className="text-xs/4 text-muted-foreground">
                            Only checked tools may be used in AI requests.
                        </p>
                    </div>
                    {dirty && (
                        <Button
                            type="button"
                            size="sm"
                            disabled={action.isPending || !connection.available || conflict}
                            onClick={() => action.mutate("consent")}
                        >
                            <CheckCircle2 /> Save approvals
                        </Button>
                    )}
                </div>
                {connection.tools.length === 0 ? (
                    <p className="text-xs/4 text-muted-foreground">
                        No administrator-approved tools are available yet. Refresh after the server is configured.
                    </p>
                ) : (
                    connection.tools.map((tool) => (
                        <div key={tool.id} className="rounded-md border border-border/70 p-3">
                                <label className="flex items-start gap-3">
                                    <Checkbox
                                        checked={draft.includes(tool.id)}
                                        disabled={toolDisabled(tool)}
                                        aria-label={`Approve ${tool.name}`}
                                        onCheckedChange={(checked) => toggleTool(tool.id, checked === true)}
                                    />
                                    <span className="min-w-0">
                                        <span className="block font-medium">{tool.name}</span>
                                        <span className="block break-words text-xs/4 text-muted-foreground">
                                            {tool.description || "No description provided."}
                                        </span>
                                        {!tool.executable && tool.eligible_reason && (
                                            <span className="block text-xs text-destructive mt-1">
                                                {tool.eligible_reason}
                                            </span>
                                        )}
                                    </span>
                            </label>
                            <details className="mt-2 text-xs/4">
                                <summary className="cursor-pointer">Review arguments and revision</summary>
                                <p className="mt-2 text-muted-foreground">
                                    External read only tool. Arguments are sent to {server?.display_name ?? connection.server_name}.
                                    Revision {tool.version}. Fingerprint {tool.fingerprint}.
                                </p>
                                {!!tool.policy?.required_scopes?.length && (
                                    <p className="text-muted-foreground">
                                        Required provider scopes: {tool.policy.required_scopes.join(", ")}
                                    </p>
                                )}
                                <p className="mt-2 font-medium">Input schema</p>
                                <pre className="max-h-64 overflow-auto whitespace-pre-wrap break-all">
                                    {JSON.stringify(tool.input_schema, null, 2)}
                                </pre>
                                {tool.output_schema && (
                                    <>
                                        <p className="mt-2 font-medium">Output schema</p>
                                        <pre className="max-h-64 overflow-auto whitespace-pre-wrap break-all">
                                            {JSON.stringify(tool.output_schema, null, 2)}
                                        </pre>
                                    </>
                                )}
                            </details>
                        </div>
                    ))
                )}
            </section>
            {activity && <McpActivityLog owner={owner} id={connection.id} />}
            {server && (
                <McpConnectionDialog
                    key={`${connection.id}-${rotate ? "open" : "closed"}`}
                    server={server}
                    connectionId={connection.id}
                    mode="rotate"
                    open={rotate}
                    onOpenChange={setRotate}
                    onCompleted={() => void onChanged()}
                />
            )}
            <AlertDialog open={confirm} onOpenChange={setConfirm}>
                <AlertDialogContent>
                    <AlertDialogTitle>Disconnect this personal account?</AlertDialogTitle>
                    <AlertDialogDescription>
                        This removes the encrypted credentials and all tool approvals from this account. It does not
                        change the administrator catalog.
                    </AlertDialogDescription>
                    <div className="flex justify-end gap-2">
                        <AlertDialogClose render={<Button type="button" variant="outline" />}>Cancel</AlertDialogClose>
                        <AlertDialogClose
                            render={
                                <Button
                                    type="button"
                                    variant="destructive"
                                    disabled={action.isPending}
                                    onClick={() => action.mutate("disconnect")}
                                />
                            }
                        >
                            Disconnect
                        </AlertDialogClose>
                    </div>
                </AlertDialogContent>
            </AlertDialog>
        </article>
    );
}
