import {
    CalendarDays,
    GitBranch,
    HardDrive,
    Hash,
    LayoutGrid,
    Mail,
    Notebook,
    Plug,
    type LucideIcon,
} from "lucide-react";
import type { McpConnection, McpServer, McpServerConfiguration } from "./api";

type Service = { id: string; title: string; description: string; icon: LucideIcon; aliases: readonly string[] };
const services: readonly Service[] = [
    {
        id: "gmail",
        title: "Gmail",
        description: "Email and drafts",
        icon: Mail,
        aliases: ["gmail", "googlemail", "gmailmcp"],
    },
    {
        id: "drive",
        title: "Google Drive",
        description: "Documents and files",
        icon: HardDrive,
        aliases: ["drive", "googledrive", "gdrive", "googledrivemcp"],
    },
    {
        id: "github",
        title: "GitHub",
        description: "Repositories and issues",
        icon: GitBranch,
        aliases: ["github", "githubmcp"],
    },
    {
        id: "calendar",
        title: "Google Calendar",
        description: "Events and scheduling",
        icon: CalendarDays,
        aliases: ["calendar", "googlecalendar", "gcal", "googlecalendarmcp"],
    },
    { id: "slack", title: "Slack", description: "Channels and messages", icon: Hash, aliases: ["slack", "slackmcp"] },
    {
        id: "microsoft",
        title: "Microsoft 365",
        description: "Mail and documents",
        icon: LayoutGrid,
        aliases: ["microsoft", "microsoft365", "m365", "office365", "ms365", "microsoftgraph"],
    },
    {
        id: "notion",
        title: "Notion",
        description: "Knowledge and pages",
        icon: Notebook,
        aliases: ["notion", "notionmcp"],
    },
    {
        id: "custom",
        title: "Custom MCP",
        description: "Approved MCP endpoint",
        icon: Plug,
        aliases: ["custom", "custommcp"],
    },
];

export type CatalogEntry = {
    id: string;
    title: string;
    description: string;
    icon: LucideIcon;
    providerId?: string;
    server?: McpServer;
    connection?: McpConnection;
    configuration?: McpServerConfiguration;
};

function normalize(name: string) {
    return name.toLowerCase().replace(/[^a-z0-9]/g, "");
}
function matches(service: Service, name: string) {
    return service.aliases.includes(normalize(name));
}

export function providerIdForServer(name: string) {
    return services.find((service) => matches(service, name))?.id ?? "custom";
}

// Compose provider labels with authoritative server and connection metadata.
// eslint-disable-next-line complexity
function entryFor(
    name: string,
    server: McpServer | undefined,
    connection: McpConnection | undefined,
    configuration: McpServerConfiguration | undefined,
    service?: Service,
): CatalogEntry {
    return {
        id: connection ? `connection:${connection.id}` : `server:${name}`,
        title: server?.display_name || configuration?.display_name || service?.title || name,
        description:
            server?.description ||
            configuration?.description ||
            service?.description ||
            "Administrator-curated read-only tools.",
        icon: service?.icon ?? Plug,
        providerId: service?.id,
        server,
        connection,
        configuration,
    };
}

/** Static cards are suggestions. All status/authorization derives from actual API data. */
export function buildCatalog(
    servers: readonly McpServer[],
    connections: readonly McpConnection[],
    configurations: readonly McpServerConfiguration[] = [],
): CatalogEntry[] {
    const byName = new Map(servers.map((server) => [server.name, server]));
    const byConfig = new Map(configurations.map((config) => [config.name, config]));
    // Revoked rows remain in Activity but must not prevent a new personal connection.
    const active = connections.filter((row) => row.status !== "revoked");
    const names = new Set([...byName.keys(), ...byConfig.keys(), ...active.map((row) => row.server_name)]);
    function configured(name: string, service?: Service) {
        const rows = active.filter((connection) => connection.server_name === name);
        const server = byName.get(name);
        const config = byConfig.get(name);
        return rows.length
            ? rows.map((row) => entryFor(name, server, row, config, service))
            : [entryFor(name, server, undefined, config, service)];
    }
    const known = services.flatMap((service): CatalogEntry[] => {
        const matching = [...names].filter((name) => matches(service, name));
        if (!matching.length) {
            return [
                {
                    id: `placeholder:${service.id}`,
                    title: service.title,
                    description: service.description,
                    icon: service.icon,
                    providerId: service.id,
                },
            ];
        }
        return matching.flatMap((name) => {
            names.delete(name);
            return configured(name, service);
        });
    });
    return [...known, ...[...names].flatMap((name) => configured(name))];
}

function toolHasApprovedExecutable(tool: {
    approved: boolean;
    executable: boolean;
}): boolean {
    return tool.approved && tool.executable;
}

export function connectionStatus(entry: CatalogEntry): { label: string; tone: "success" | "warning" | "neutral" } {
    const connection = entry.connection;
    if (!connection) return connectionNotConfigured(entry);
    if (!connection.available || !entry.server) return { label: "Configuration changed", tone: "warning" };
    if (connection.status !== "connected") return { label: "Needs attention", tone: "warning" };
    if (!connection.tools.length) return { label: "No available tools", tone: "warning" };
    const hasExecutableTool = connection.tools.some(toolHasApprovedExecutable);
    if (!hasExecutableTool) return { label: "Permissions required", tone: "warning" };
    return { label: "Connected", tone: "success" };
}

function connectionNotConfigured(entry: CatalogEntry): { label: string; tone: "success" | "warning" | "neutral" } {
    if (entry.server) return { label: "Not connected", tone: "neutral" };
    const config = entry.configuration;
    if (config && config.status === "invalid") return { label: "Configuration invalid", tone: "warning" };
    if (config) {
        if (config.enabled) return { label: "Configuration unavailable", tone: "warning" };
        return { label: "Disabled", tone: "neutral" };
    }
    return { label: "Not configured", tone: "neutral" };
}

export function filterCatalog(entries: readonly CatalogEntry[], search: string) {
    const query = search.trim().toLowerCase();
    return entries.filter((entry) =>
        `${entry.title} ${entry.description} ${entry.server?.name ?? ""} ${connectionStatus(entry).label}`
            .toLowerCase()
            .includes(query),
    );
}
