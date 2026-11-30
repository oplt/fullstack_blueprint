import { useState, type FormEvent } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { connect, type McpServer } from "./api";

export function McpConnectionDialog({ server, onConnected, onCancel }: { server: McpServer; onConnected: () => void; onCancel: () => void }) {
    const [token, setToken] = useState("");
    const [pending, setPending] = useState(false);
    const [error, setError] = useState(false);
    async function submit(event: FormEvent<HTMLFormElement>) {
        event.preventDefault();
        if (pending) return;
        setPending(true);
        setError(false);
        try {
            await connect(server.name, token);
            setToken("");
            onConnected();
        } catch {
            setError(true);
        } finally {
            setPending(false);
        }
    }
    return <form onSubmit={submit} className="flex flex-col gap-ui-sm rounded-lg border border-border p-ui-md">
        <h3>Connect {server.name}</h3>
        <p>Remote host: {server.host}. Use a dedicated, least-privilege read-only token. Approved tool arguments will be sent to this service.</p>
        {server.auth === "bearer" && <div className="flex flex-col gap-ui-xs">
            <Label htmlFor="mcp-bearer">Bearer token</Label>
            <Input id="mcp-bearer" type="password" autoComplete="off" value={token} maxLength={8192} required onChange={e => setToken(e.target.value)} />
        </div>}
        {error && <p role="alert">Connection could not be saved. Check configuration or credentials.</p>}
        <div className="flex flex-wrap gap-ui-sm">
            <Button type="submit" disabled={pending}>{pending ? "Connecting…" : "Connect"}</Button>
            <Button type="button" variant="outline" disabled={pending} onClick={onCancel}>Cancel</Button>
        </div>
    </form>;
}
