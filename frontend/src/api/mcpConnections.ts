import { apiFetch } from "@/lib/api";
import type { ConnectionView } from "@/lib/generated/types";

export const listMcpConnections = (signal?: AbortSignal) =>
    apiFetch<ConnectionView[]>("/mcp/connections", { signal });
