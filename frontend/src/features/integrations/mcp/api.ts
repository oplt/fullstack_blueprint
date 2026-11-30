import { apiFetch } from "@/lib/api";
import type { ConnectionView, CredentialUpdateRequest, ServerView } from "@/lib/generated/types";

export type McpServer = ServerView;
export type McpConnection = ConnectionView;
export type McpTool = ConnectionView["tools"][number];
export type McpAudit = { action: string; created_at: string; metadata: Record<string, unknown> };

/**
 * These admin configuration shapes are defined locally until the backend
 * configuration endpoints are included in the generated OpenAPI contract.
 */
export type McpServerConfiguration = {
    name: string;
    endpoint: string;
    display_name: string;
    description: string;
    auth: "bearer" | "none";
    transport: string;
    enabled: boolean;
    read_only_tools: string[];
    capabilities: string[];
    setup_url: string | null;
    revision: string;
    source?: string;
};

export type McpServerConfigurationWrite = {
    endpoint: string;
    display_name: string;
    description: string;
    auth: "bearer" | "none";
    transport: string;
    enabled: boolean;
    read_only_tools: string[];
    capabilities: string[];
    setup_url: string | null;
    expected_revision: string | null;
};

const base = "/mcp";
const path = (id: string) => `${base}/connections/${encodeURIComponent(id)}`;
export const listServers = (signal?: AbortSignal) => apiFetch<McpServer[]>(`${base}/servers`, { signal });
export const listConnections = (signal?: AbortSignal) => apiFetch<McpConnection[]>(`${base}/connections`, { signal });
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
export const listActivity = (id: string, signal?: AbortSignal) =>
    apiFetch<McpAudit[]>(`${path(id)}/activity`, { signal });
export const listConfigurations = (signal?: AbortSignal) =>
    apiFetch<McpServerConfiguration[]>(`${base}/admin/servers`, { signal });
export const saveConfiguration = (name: string, payload: McpServerConfigurationWrite) =>
    apiFetch<McpServerConfiguration>(`${base}/admin/servers/${encodeURIComponent(name)}`, {
        method: "PUT",
        body: JSON.stringify(payload),
    });
