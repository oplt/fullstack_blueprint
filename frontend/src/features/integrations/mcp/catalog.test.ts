import { describe, expect, it } from "vitest";
import type { McpConnection, McpServer } from "./api";
import { buildCatalog, connectionStatus, filterCatalog } from "./catalog";

const server = (name: string): McpServer => ({ name, host: "tools.example.test", auth: "none", description: "" });
const connection = (serverName: string, id = serverName): McpConnection => ({
    id,
    server_name: serverName,
    status: "connected",
    available: true,
    generation: 1,
    discovered_at: null,
    last_checked_at: null,
    tools: [
        {
            id: `${id}-tool`,
            name: "search",
            description: "",
            approved: true,
            executable: true,
            eligible_reason: null,
            version: 1,
            input_schema: { type: "object" },
            fingerprint: "test",
        },
    ],
});

describe("integration catalog", () => {
    it("displays eight informational services without inventing connections", () => {
        const entries = buildCatalog([], []);
        expect(entries.map((entry) => entry.title)).toEqual([
            "Gmail",
            "Google Drive",
            "GitHub",
            "Google Calendar",
            "Slack",
            "Microsoft 365",
            "Notion",
            "Custom MCP",
        ]);
        expect(entries.every((entry) => connectionStatus(entry).label === "Not configured")).toBe(true);
    });

    it("merges configured servers and real connections, including hyphenated provider names", () => {
        const entries = buildCatalog([server("github"), server("google-drive")], [connection("github")]);
        expect(entries).toHaveLength(8);
        expect(connectionStatus(entries.find((entry) => entry.title === "GitHub")!).label).toBe("Connected");
        expect(connectionStatus(entries.find((entry) => entry.title === "Google Drive")!).label).toBe("Not connected");
        expect(filterCatalog(entries, "github")).toHaveLength(1);
        expect(filterCatalog(entries, " GITHUB ")[0]?.connection?.id).toBe("github");
    });

    it("retains extra configured and orphaned services and reports configuration changes", () => {
        const entries = buildCatalog([server("research")], [connection("notion"), connection("old-server")]);
        expect(entries.find((entry) => entry.title === "research")?.server?.name).toBe("research");
        expect(connectionStatus(entries.find((entry) => entry.title === "Notion")!).label).toBe(
            "Configuration changed",
        );
        expect(entries.find((entry) => entry.connection?.id === "old-server")).toBeDefined();
    });

    it("allows reconnecting a revoked account without claiming it is active", () => {
        const entries = buildCatalog([server("github")], [{ ...connection("github"), status: "revoked" }]);
        const github = entries.find((entry) => entry.title === "GitHub")!;
        expect(github.connection).toBeUndefined();
        expect(connectionStatus(github).label).toBe("Not connected");
    });

    it("does not report unhealthy connections as connected", () => {
        const entries = buildCatalog([server("github")], [{ ...connection("github"), status: "unhealthy" }]);
        expect(connectionStatus(entries.find((entry) => entry.title === "GitHub")!).label).toBe("Needs attention");
    });

    it("distinguishes empty or unapproved tool catalogs from usable connections", () => {
        const noTools = buildCatalog([server("github")], [{ ...connection("github"), tools: [] }]);
        expect(connectionStatus(noTools.find((entry) => entry.title === "GitHub")!).label).toBe("No available tools");
        const noConsent = buildCatalog(
            [server("github")],
            [{ ...connection("github"), tools: [{ ...connection("github").tools[0]!, approved: false }] }],
        );
        expect(connectionStatus(noConsent.find((entry) => entry.title === "GitHub")!).label).toBe(
            "Permissions required",
        );
    });

    it("reports permissions required when approved tools are not executable due to missing scopes", () => {
        const scoped = connection("github");
        scoped.tools[0] = {
            ...scoped.tools[0]!,
            approved: true,
            executable: false,
            eligible_reason: "missing provider scopes: issues:read",
        };
        const entries = buildCatalog([server("github")], [scoped]);
        expect(connectionStatus(entries.find((entry) => entry.title === "GitHub")!).label).toBe("Permissions required");
    });

    it("reports connected when approved tools are executable", () => {
        const scoped = connection("github");
        scoped.tools[0] = { ...scoped.tools[0]!, approved: true, executable: true, eligible_reason: null };
        const entries = buildCatalog([server("github")], [scoped]);
        expect(connectionStatus(entries.find((entry) => entry.title === "GitHub")!).label).toBe("Connected");
    });
});
