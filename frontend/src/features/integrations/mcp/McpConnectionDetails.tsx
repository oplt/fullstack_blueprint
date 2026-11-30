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
    if (!connection.available) return { label: "Configuration changed", variant: "warning" };
    if (connection.status === "connected") return { label: "Healthy", variant: "success" };
    if (connection.status === "unhealthy") return { label: "Needs attention", variant: "destructive" };
    return { label: connection.status, variant: "outline" };
}

function safeError(error: unknown): string {
    if (error instanceof ApiError && error.status === 409)
        return "This connection changed in another tab. Refresh and review the tools again.";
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
    const draft = draftState?.ids ?? approvedIds;
    const dirty = !sameIds(draft, approvedIds);
    const conflict = dirty && draftState !== null && draftState.generation !== connection.generation;

    const action = useMutation({
        mutationFn: async (kind: "test" | "discover" | "disconnect" | "consent") => {
            if (kind === "test") return testConnection(connection.id);
            if (kind === "discover") return discover(connection.id);
            if (kind === "disconnect") return disconnect(connection.id);
            return setConsent(connection.id, draft, connection.generation);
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
        const ids = checked ? [...new Set([...draft, id])] : draft.filter((value) => value !== id);
        setDraftState({ ids, generation: draftState?.generation ?? connection.generation });
    }

    const approvedCount = approvedIds.length;
    return (
        <article className="flex flex-col gap-ui-md rounded-lg border border-border bg-card p-ui-md">
            <div className="flex flex-wrap items-start justify-between gap-ui-sm">
                <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-ui-xs">
                        <h3 className="text-heading-md">{server?.display_name ?? connection.server_name}</h3>
                        <Badge variant={state.variant}>{state.label}</Badge>
                    </div>
                    <p className="mt-ui-2xs text-body-sm text-muted-foreground">
                        {approvedCount} of {connection.tools.length} discovered tools approved ·{" "}
                        {connection.server_name}
                    </p>
                </div>
                <span className="text-body-sm text-muted-foreground">
                    {connection.last_checked_at
                        ? `Checked ${new Date(connection.last_checked_at).toLocaleString()}`
                        : "Not checked"}
                </span>
            </div>
            {!connection.available && (
                <p role="alert" className="rounded-md border border-warning/40 bg-warning/10 p-ui-sm text-body-sm">
                    The administrator changed this server. Reconnect before using it.
                </p>
            )}
            {connection.error_code && (
                <p role="alert" className="text-body-sm text-destructive">
                    Last check: {connection.error_code.replaceAll("_", " ")}.
                </p>
            )}
            <div className="flex flex-wrap gap-ui-xs">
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
                {server && (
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
                <p role="alert" className="text-body-sm text-destructive">
                    {error}
                </p>
            )}
            {conflict && (
                <div role="alert" className="grid gap-ui-xs">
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
            <section aria-labelledby={`mcp-tools-${connection.id}`} className="flex flex-col gap-ui-sm">
                <div className="flex flex-wrap items-center justify-between gap-ui-xs">
                    <div>
                        <h4 id={`mcp-tools-${connection.id}`} className="text-heading-sm">
                            Review tools
                        </h4>
                        <p className="text-body-sm text-muted-foreground">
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
                    <p className="text-body-sm text-muted-foreground">
                        No administrator-approved tools are available yet. Refresh after the server is configured.
                    </p>
                ) : (
                    connection.tools.map((tool) => (
                        <div key={tool.id} className="rounded-md border border-border/70 p-ui-sm">
                            <label className="flex items-start gap-ui-sm">
                                <Checkbox
                                    checked={draft.includes(tool.id)}
                                    disabled={action.isPending || !connection.available}
                                    aria-label={`Approve ${tool.name}`}
                                    onCheckedChange={(checked) => toggleTool(tool.id, checked === true)}
                                />
                                <span className="min-w-0">
                                    <span className="block font-medium">{tool.name}</span>
                                    <span className="block break-words text-body-sm text-muted-foreground">
                                        {tool.description || "No description provided."}
                                    </span>
                                </span>
                            </label>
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
                    <div className="flex justify-end gap-ui-xs">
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
