import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Checkbox } from "@/components/ui/checkbox";
import { RefreshCw, Unplug } from "lucide-react";
import { discover, disconnect, setConsent, type McpConnection } from "./api";
import { McpActivityLog } from "./McpActivityLog";

export function McpConnectionDetails({ owner, connection, onChanged }: { owner: string; connection: McpConnection; onChanged: () => Promise<void> }) {
    const [activity, setActivity] = useState(false);
    const [confirm, setConfirm] = useState(false);
    const mutation = useMutation({
        mutationFn: async (operation: "discover" | "disconnect" | string[]) => {
            if (operation === "discover") return discover(connection.id);
            if (operation === "disconnect") return disconnect(connection.id);
            return setConsent(connection.id, operation);
        },
        onSuccess: onChanged,
    });
    function toggle(id: string, checked: boolean) {
        const selected = connection.tools.filter(tool => tool.approved).map(tool => tool.id);
        mutation.mutate(checked ? [...selected, id] : selected.filter(value => value !== id));
    }
    return <article className="flex flex-col gap-ui-sm rounded-lg border border-border p-ui-md">
        <div className="flex flex-wrap items-center justify-between gap-ui-sm">
            <h3>{connection.server_name}</h3>
            <Badge variant="outline">{connection.available ? "Configured" : "Reconnect required"}</Badge>
        </div>
        <div className="flex flex-wrap gap-ui-sm">
            <Button type="button" variant="outline" disabled={mutation.isPending || !connection.available} onClick={() => mutation.mutate("discover")}><RefreshCw /> Discover tools</Button>
            <Button type="button" variant="outline" disabled={mutation.isPending} onClick={() => setActivity(value => !value)}>{activity ? "Hide activity" : "Activity"}</Button>
            <Button type="button" variant="outline" disabled={mutation.isPending} onClick={() => setConfirm(true)}><Unplug /> Disconnect</Button>
        </div>
        {confirm && <div role="group" aria-label="Confirm disconnect" className="flex flex-wrap items-center gap-ui-sm">
            <p>Remove local credentials and all tool approvals?</p>
            <Button type="button" variant="destructive" disabled={mutation.isPending} onClick={() => mutation.mutate("disconnect")}>Confirm disconnect</Button>
            <Button type="button" variant="outline" onClick={() => setConfirm(false)}>Cancel</Button>
        </div>}
        {mutation.isError && <p role="alert">Operation failed. Check configuration and try again.</p>}
        {mutation.isPending && <p role="status">Saving…</p>}
        <h4>Approved read-only tools</h4>
        {connection.tools.length === 0 && <p>Discover tools to review administrator-approved capabilities.</p>}
        {connection.tools.map(tool => <div key={tool.id} className="flex flex-col gap-ui-xs">
            <label className="flex items-center gap-ui-sm">
                <Checkbox checked={tool.approved} disabled={mutation.isPending || !connection.available} aria-label={`Approve ${tool.name}`} onCheckedChange={checked => toggle(tool.id, checked === true)} />
                <span>{tool.name}</span>
            </label>
            <p className="text-muted-foreground break-words">Remote description (untrusted): {tool.description}</p>
            {tool.approved && <code className="break-all text-muted-foreground">{tool.id}</code>}
        </div>)}
        {activity && <McpActivityLog owner={owner} id={connection.id} />}
    </article>;
}
