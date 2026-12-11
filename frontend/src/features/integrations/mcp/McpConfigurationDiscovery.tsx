import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { discoverConfiguration } from "./api";
import type { DiscoveredTool } from "@/lib/generated/types";

export function McpConfigurationDiscovery({
    endpoint,
    auth,
    onSelect,
}: {
    endpoint: string;
    auth: "none" | "bearer";
    onSelect: (name: string) => void;
}) {
    const [token, setToken] = useState("");
    const [tools, setTools] = useState<DiscoveredTool[]>([]);
    const [pending, setPending] = useState(false);
    const [error, setError] = useState(false);
    const [search, setSearch] = useState("");
    const [visibleCount, setVisibleCount] = useState(24);
    const matching = tools.filter((tool) => tool.name.toLowerCase().includes(search.trim().toLowerCase()));
    async function discover() {
        setPending(true);
        setTools([]);
        setError(false);
        setSearch("");
        setVisibleCount(24);
        try {
            setTools(await discoverConfiguration({ endpoint, auth, bearer_token: auth === "bearer" ? token : null }));
        } catch {
            setError(true);
        } finally {
            setToken("");
            setPending(false);
        }
    }
    return (
        <div className="grid gap-2">
            {auth === "bearer" && (
                <>
                    <Label htmlFor="mcp-preview-token">Temporary discovery token</Label>
                    <Input
                        id="mcp-preview-token"
                        type="password"
                        autoComplete="off"
                        value={token}
                        onChange={(e) => setToken(e.target.value)}
                        disabled={pending}
                    />
                </>
            )}
            <Button
                type="button"
                variant="outline"
                disabled={pending || !endpoint || (auth === "bearer" && !token)}
                onClick={() => void discover()}
            >
                {pending ? "Discovering…" : "Discover tools for review"}
            </Button>
            <p className="text-xs text-muted-foreground">
                Discovery does not invoke or approve tools. Review schemas and descriptions before selecting read-only
                tools. Temporary tokens are not saved.
            </p>
            {error && <p role="alert">Discovery failed. Check the endpoint and credential.</p>}
            {tools.length > 0 && (
                <>
                    <Label htmlFor="mcp-preview-search">Filter discovered tools</Label>
                    <Input
                        id="mcp-preview-search"
                        value={search}
                        onChange={(event) => {
                            setSearch(event.target.value);
                            setVisibleCount(24);
                        }}
                    />
                    <p role="status">{matching.length} matching tools</p>
                </>
            )}
            {matching.slice(0, visibleCount).map((tool) => (
                <details key={tool.name}>
                    <summary>{tool.name}</summary>
                    <p className="text-sm">{tool.description}</p>
                    <p className="break-all text-xs text-muted-foreground">Fingerprint {tool.fingerprint}</p>
                    <p className="text-xs font-medium">Input schema</p>
                    <pre className="overflow-auto text-xs">{JSON.stringify(tool.input_schema, null, 2)}</pre>
                    {tool.output_schema && (
                        <>
                            <p className="text-xs font-medium">Output schema</p>
                            <pre className="overflow-auto text-xs">{JSON.stringify(tool.output_schema, null, 2)}</pre>
                        </>
                    )}
                    <Button type="button" variant="outline" onClick={() => onSelect(tool.name)}>
                        Select {tool.name} as read-only
                    </Button>
                </details>
            ))}
            {matching.length > visibleCount && (
                <Button type="button" variant="outline" onClick={() => setVisibleCount((count) => count + 24)}>
                    Show more tools
                </Button>
            )}
        </div>
    );
}
