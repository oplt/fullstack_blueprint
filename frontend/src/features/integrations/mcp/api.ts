import { apiFetch } from "@/lib/api";

export type McpServer = { name: string; host: string; auth: "none" | "bearer" };
export type McpTool = { id: string; name: string; description: string; approved: boolean };
export type McpConnection = { id: string; server_name: string; available: boolean; discovered_at: string | null; tools: McpTool[] };
export type McpAudit = { action: string; created_at: string; metadata: Record<string, unknown> };
const base = "/mcp";
const path = (id: string) => `${base}/connections/${encodeURIComponent(id)}`;
export const listServers = (signal?: AbortSignal) => apiFetch<McpServer[]>(`${base}/servers`, { signal });
export const listConnections = (signal?: AbortSignal) => apiFetch<McpConnection[]>(`${base}/connections`, { signal });
export const connect = (server_name: string, bearer_token: string) => apiFetch<McpConnection>(`${base}/connections`, {
    method: "POST", body: JSON.stringify({ server_name, bearer_token: bearer_token || null }),
});
export const discover = (id: string) => apiFetch<McpConnection>(`${path(id)}/discover`, { method: "POST" });
export const setConsent = (id: string, tool_ids: string[]) => apiFetch<McpConnection>(`${path(id)}/tools`, {
    method: "PUT", body: JSON.stringify({ tool_ids }),
});
export const disconnect = (id: string) => apiFetch<void>(path(id), { method: "DELETE" });
export const listActivity = (id: string, signal?: AbortSignal) => apiFetch<McpAudit[]>(`${path(id)}/activity`, { signal });
