import { useState, type FormEvent } from "react";
import { Eye, EyeOff, ExternalLink, KeyRound } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
    Dialog,
    DialogClose,
    DialogContent,
    DialogDescription,
    DialogFooter,
    DialogHeader,
    DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { ApiError } from "@/lib/api";
import { connect, rotateCredentials, type McpConnection, type McpServer } from "./api";

type Props = {
    server: McpServer;
    connectionId?: string;
    mode?: "connect" | "rotate";
    open: boolean;
    onOpenChange: (open: boolean) => void;
    onCompleted: (connection: McpConnection) => void;
};

function safeError(error: unknown, mode: "connect" | "rotate"): string {
    if (error instanceof ApiError && error.status === 429) return "The provider is busy. Try again shortly.";
    if (error instanceof ApiError && error.status === 403)
        return "The provider denied access. Check account permissions.";
    if (error instanceof ApiError && error.status === 504) return "The provider timed out. Try verifying again.";
    if (error instanceof ApiError && error.status === 422) return "Check the credential and try again.";
    return mode === "rotate"
        ? "The connection could not be verified. Existing credentials were kept."
        : "The connection could not be verified. No credentials were saved.";
}

// This form intentionally keeps the security states together: auth mode, verification,
// ephemeral secret cleanup, and safe error copy are one interaction boundary.
// eslint-disable-next-line complexity
export function McpConnectionDialog({
    server,
    connectionId,
    mode = "connect",
    open,
    onOpenChange,
    onCompleted,
}: Props) {
    const [token, setToken] = useState("");
    const [label, setLabel] = useState("");
    const [showToken, setShowToken] = useState(false);
    const [pending, setPending] = useState(false);
    const [error, setError] = useState<string | null>(null);

    async function submit(event: FormEvent<HTMLFormElement>) {
        event.preventDefault();
        if (pending || (mode === "rotate" && !connectionId)) return;
        setPending(true);
        setError(null);
        try {
            const connection =
                mode === "rotate" && connectionId
                    ? await rotateCredentials(connectionId, { bearer_token: token || null })
                    : await connect(server.name, token || null, label.trim() || null);
            setToken("");
            setLabel("");
            onOpenChange(false);
            onCompleted(connection);
        } catch (submitError) {
            setError(safeError(submitError, mode));
        } finally {
            setPending(false);
        }
    }

    const isBearer = server.auth === "bearer";
    const title =
        mode === "rotate"
            ? `Rotate ${server.display_name ?? server.name}`
            : `Connect ${server.display_name ?? server.name}`;
    return (
        <Dialog
            open={open}
            onOpenChange={(next) => {
                if (pending) return;
                if (!next) {
                    setToken("");
                    setLabel("");
                    setShowToken(false);
                    setError(null);
                }
                onOpenChange(next);
            }}
        >
            <DialogContent className="sm:max-w-lg">
                <DialogHeader>
                    <DialogTitle>{title}</DialogTitle>
                    <DialogDescription>
                        {server.description || "Connect a personal account to the administrator-curated MCP service."}
                    </DialogDescription>
                </DialogHeader>
                <form onSubmit={submit} className="flex flex-col gap-4">
                    <div className="rounded-md border border-border bg-muted/30 p-3 text-xs/4">
                        <p className="font-medium">Personal, read-only access</p>
                        <p className="mt-1 text-muted-foreground">
                            Only administrator-approved read-only tools can be used. Credentials are sent to{" "}
                            {server.host} and are never shown again.
                        </p>
                    </div>
                    {server.setup_url && (
                        <a
                            className="inline-flex items-center gap-1 text-xs/4 underline underline-offset-4"
                            href={server.setup_url}
                            target="_blank"
                            rel="noreferrer"
                        >
                            View setup documentation <ExternalLink aria-hidden="true" className="size-3.5" />
                        </a>
                    )}
                    {mode === "connect" && (
                        <div className="flex flex-col gap-2">
                            <Label htmlFor="mcp-account-label">Account label (optional)</Label>
                            <Input
                                id="mcp-account-label"
                                value={label}
                                maxLength={120}
                                onChange={(event) => setLabel(event.target.value)}
                            />
                        </div>
                    )}
                    {isBearer ? (
                        <div className="flex flex-col gap-2">
                            <Label htmlFor="mcp-bearer-token">Bearer token</Label>
                            <div className="relative">
                                <KeyRound
                                    aria-hidden="true"
                                    className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground"
                                />
                                <Input
                                    id="mcp-bearer-token"
                                    className="pr-10 pl-9"
                                    type={showToken ? "text" : "password"}
                                    autoComplete="new-password"
                                    value={token}
                                    maxLength={8192}
                                    required
                                    aria-describedby="mcp-bearer-help"
                                    onChange={(event) => setToken(event.target.value)}
                                />
                                <Button
                                    type="button"
                                    variant="ghost"
                                    size="icon-sm"
                                    className="absolute right-2 top-1/2 -translate-y-1/2 text-muted-foreground"
                                    aria-label={showToken ? "Hide bearer token" : "Show bearer token"}
                                    onClick={() => setShowToken((visible) => !visible)}
                                >
                                    {showToken ? (
                                        <EyeOff aria-hidden="true" className="size-4" />
                                    ) : (
                                        <Eye aria-hidden="true" className="size-4" />
                                    )}
                                </Button>
                            </div>
                            <p id="mcp-bearer-help" className="text-xs/4 text-muted-foreground">
                                Manual setup. Use a dedicated token with only the required read permissions.
                            </p>
                        </div>
                    ) : (
                        <p className="text-xs/4 text-muted-foreground">
                            This service does not require a credential. The server handshake will verify access.
                        </p>
                    )}
                    {error && (
                        <p role="alert" className="text-xs/4 text-destructive">
                            {error}
                        </p>
                    )}
                    <DialogFooter>
                        <DialogClose render={<Button type="button" variant="outline" disabled={pending} />}>
                            Cancel
                        </DialogClose>
                        <Button type="submit" disabled={pending || (isBearer && !token)}>
                            {pending ? "Verifying…" : mode === "rotate" ? "Verify and replace" : "Verify and connect"}
                        </Button>
                    </DialogFooter>
                </form>
            </DialogContent>
        </Dialog>
    );
}
