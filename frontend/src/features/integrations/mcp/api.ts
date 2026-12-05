import { apiFetch } from "@/lib/api";
import { listMcpConnections } from "@/api/mcpConnections";
import type {
    AuditPage,
    ConnectionPage,
    ConnectionView,
    CredentialUpdateRequest,
    ServerConfigurationView,
    ServerConfigurationWrite,
    ServerView,
    ServerDiscoveryRequest,
    DiscoveredTool,
} from "@/lib/generated/types";

export type McpServer = ServerView;
export type McpConnection = ConnectionView;
export type McpTool = ConnectionView["tools"][number];
export type McpServerConfiguration = ServerConfigurationView;
export type McpServerConfigurationWrite = ServerConfigurationWrite;

const base = "/mcp";
export const discoverConfiguration = (payload: ServerDiscoveryRequest) =>
    apiFetch<DiscoveredTool[]>(`${base}/admin/servers/discover`, {
        method: "POST",
        body: JSON.stringify(payload),
    });
const path = (id: string) => `${base}/connections/${encodeURIComponent(id)}`;
export const listServers = (signal?: AbortSignal) => apiFetch<McpServer[]>(`${base}/servers`, { signal });
export const listConnections = listMcpConnections;
export const connect = (serverName: string, bearerToken: string | null) =>
    apiFetch<McpConnection>(`${base}/connections`, {
        method: "POST",
        body: JSON.stringify({ server_name: serverName, bearer_token: bearerToken }),
    });
export const testConnection = (id: string) => apiFetch<McpConnection>(`${path(id)}/test`, { method: "POST" });
export const rotateCredentials = (id: string, credentials: CredentialUpdateRequest) =>
    apiFetch<McpConnection>(`${path(id)}/credentials`, { method: "PATCH", body: JSON.stringify(credentials) });
export const discover = (id: string) => apiFetch<McpConnection>(`${path(id)}/discover`, { method: "POST" });
export const setConsent = (id: string, toolIds: string[], version: number) =>
    apiFetch<McpConnection>(`${path(id)}/tools`, {
        method: "PUT",
        body: JSON.stringify({ tool_ids: toolIds, version }),
    });
export const disconnect = (id: string) => apiFetch<void>(path(id), { method: "DELETE" });
export const listActivity = (id: string, cursor: string | null, signal?: AbortSignal) =>
    apiFetch<AuditPage>(
        `${path(id)}/activity/page${cursor ? `?cursor=${encodeURIComponent(cursor)}` : ""}`,
        { signal },
    );
export const listArchivedConnections = (cursor: string | null, signal?: AbortSignal) =>
    apiFetch<ConnectionPage>(
        `${base}/connections/page?archived=true${cursor ? `&cursor=${encodeURIComponent(cursor)}` : ""}`,
        { signal },
    );
export const listConfigurations = (signal?: AbortSignal) =>
    apiFetch<McpServerConfiguration[]>(`${base}/admin/servers`, { signal });
export const saveConfiguration = (name: string, payload: McpServerConfigurationWrite) =>
    apiFetch<McpServerConfiguration>(`${base}/admin/servers/${encodeURIComponent(name)}`, {
        method: "PUT",
        body: JSON.stringify(payload),
    });

export const disableConfiguration = (name: string, revision: string | null) =>
    apiFetch<McpServerConfiguration>(`${base}/admin/servers/${encodeURIComponent(name)}/disable`, {
        method: "POST",
        body: JSON.stringify({ expected_revision: revision }),
    });

export const deleteConfiguration = (name: string, revision: string | null) =>
    apiFetch<void>(`${base}/admin/servers/${encodeURIComponent(name)}`, {
        method: "DELETE",
        body: JSON.stringify({ expected_revision: revision }),
    });

export const resetConfiguration = (name: string, revision: string | null) =>
    apiFetch<void>(`${base}/admin/servers/${encodeURIComponent(name)}/reset`, {
        method: "POST",
        body: JSON.stringify({ expected_revision: revision }),
    });
