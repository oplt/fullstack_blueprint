import { apiFetch, apiFetchStream, paginationParams, type ApiRequestOptions, type Paginated } from "@/lib/api";
import type { MemoryItemResponse, MemoryVersionResponse, MemoryWriteResponse } from "@/lib/generated/types";

const BASE = "/memory";

export type MemoryItem = MemoryItemResponse;
export type MemoryVersion = MemoryVersionResponse;

export type MemoryAuditLog = {
    id: string;
    user_id: string | null;
    agent_id: string | null;
    run_id: string | null;
    project_id: string | null;
    operation: string;
    external_memory_id: string | null;
    memory_level: string | null;
    memory_type: string | null;
    source_ref: string | null;
    created_at: string;
};

export async function listMemories(
    options: {
        memoryLevel?: string;
        projectId?: string;
        agentId?: string;
        runId?: string;
        status?: string;
        limit?: number;
        offset?: number;
        signal?: AbortSignal;
    } = {},
): Promise<Paginated<MemoryItem>> {
    const search = paginationParams(options);
    if (options.memoryLevel) search.set("memory_level", options.memoryLevel);
    if (options.projectId) search.set("project_id", options.projectId);
    if (options.agentId) search.set("agent_id", options.agentId);
    if (options.runId) search.set("run_id", options.runId);
    if (options.status) search.set("status", options.status);
    return apiFetch(`${BASE}?${search}`, { signal: options.signal });
}

export async function searchMemories(
    payload: {
        query: string;
        agent_id?: string;
        run_id?: string;
        project_id?: string;
        memory_levels?: string[];
        limit?: number;
    },
    options?: ApiRequestOptions,
): Promise<{ items: MemoryItem[]; status: "ok" | "partial" }> {
    const response = await apiFetchStream(`${BASE}/search`, {
        method: "POST",
        body: JSON.stringify({
            agent_id: "default",
            limit: 10,
            ...payload,
        }),
        signal: options?.signal,
    });
    const items: MemoryItem[] = await response.json();
    const status = response.headers.get("X-Memory-Search-Status");
    return { items, status: status === null || status === "ok" ? "ok" : "partial" };
}

export async function getMemory(memoryId: string, options?: ApiRequestOptions): Promise<MemoryItem> {
    return apiFetch(`${BASE}/${encodeURIComponent(memoryId)}`, options);
}

export async function listMemoryVersions(memoryId: string, options?: ApiRequestOptions): Promise<MemoryVersion[]> {
    return apiFetch(`${BASE}/${encodeURIComponent(memoryId)}/versions`, options);
}

export type MemoryRelationTarget = {
    id: string;
    relation: string;
};

export type MemoryRelationSummary = {
    targets: MemoryRelationTarget[];
    status: string | null;
};

function parseRelationEntry(entry: unknown): MemoryRelationTarget | null {
    if (!entry || typeof entry !== "object") return null;
    const record = entry as Record<string, unknown>;
    const id = typeof record.existing_id === "string" ? record.existing_id : "";
    const relation = typeof record.relation === "string" ? record.relation : "";
    if (!id || (relation !== "contradicts" && relation !== "extends" && relation !== "equivalent")) {
        return null;
    }
    return { id, relation };
}

export function extractMemoryRelations(item: MemoryItem): MemoryRelationSummary {
    const provenance = item.metadata.provenance ?? {};
    const seen = new Map<string, MemoryRelationTarget>();
    const rawConsolidation = Array.isArray(provenance.consolidation) ? provenance.consolidation : [];
    for (const entry of rawConsolidation) {
        const parsed = parseRelationEntry(entry);
        if (parsed) seen.set(`${parsed.relation}:${parsed.id}`, parsed);
    }
    const rawConflicts = Array.isArray(provenance.conflicts_with) ? provenance.conflicts_with : [];
    for (const id of rawConflicts) {
        if (typeof id === "string" && id) seen.set(`contradicts:${id}`, { id, relation: "contradicts" });
    }
    const status = typeof provenance.consolidation_status === "string" ? provenance.consolidation_status : null;
    return { targets: Array.from(seen.values()), status };
}

export function memoryReference(item: MemoryItem): string {
    return item.registry_id ? `registry:${item.registry_id}` : item.id;
}

export async function reviewMemory(item: MemoryItem, action: "confirm" | "reject"): Promise<MemoryItem> {
    const result = await apiFetch<MemoryItem>(`${BASE}/${encodeURIComponent(memoryReference(item))}/${action}`, {
        method: "POST",
        headers: { "If-Match": `"${item.metadata.version ?? 1}"` },
        body: action === "confirm" ? JSON.stringify({ consent_status: "explicit" }) : undefined,
    });
    if (result.status !== (action === "confirm" ? "active" : "rejected")) {
        throw new Error("Memory review did not complete. Refresh before retrying.");
    }
    return result;
}

export async function correctMemory(item: MemoryItem, content: string, reason: string): Promise<MemoryWriteResponse> {
    const result = await apiFetch<MemoryWriteResponse>(`${BASE}/${encodeURIComponent(memoryReference(item))}/correct`, {
        method: "POST",
        headers: { "If-Match": `"${item.metadata.version ?? 1}"` },
        body: JSON.stringify({ content, reason }),
    });
    if (!result.accepted || result.status !== "active")
        throw new Error(correctionErrorMessage(result.rejection_reason));
    return result;
}

const CORRECTION_REJECTION_MESSAGES: Record<string, string> = {
    version_chain_changed: "This memory changed. Refresh before correcting.",
    embedding_unavailable: "Memory embedding is unavailable. Try again later.",
    native_write_failed: "Memory could not be saved. Try again later.",
    mem0_unavailable: "Memory is temporarily unavailable. Try again later.",
    remote_write_failed: "Memory could not be saved. Try again later.",
    remote_write_uncertain: "The write outcome is uncertain. Refresh before retrying.",
    memory_disabled: "Memory writes are disabled.",
    memory_write_disabled: "Memory writes are disabled.",
    sensitive_information: "The correction contains sensitive information and was not saved.",
    consent_required: "Explicit consent is required before saving this correction.",
    consent_withdrawn: "Withdrawn memory cannot be corrected.",
    confidence_below_threshold: "The correction did not meet the memory quality threshold.",
    project_scope_required: "This memory needs an authorized project.",
};

export function correctionErrorMessage(reason: string | null | undefined): string {
    return (reason && CORRECTION_REJECTION_MESSAGES[reason]) || "Correction was not saved.";
}

export async function downloadMemoryExport(): Promise<"ok" | "partial"> {
    const response = await apiFetchStream(`${BASE}/export`, { cache: "no-store" });
    const blob = await response.blob();
    const lastLine = (await blob.slice(-4096).text()).trim().split("\n").at(-1);
    let summary: unknown;
    try {
        summary = JSON.parse(lastLine ?? "null");
    } catch {
        throw new Error("Export incomplete: final summary is missing.");
    }
    if (
        typeof summary !== "object" ||
        summary === null ||
        !("kind" in summary) ||
        summary.kind !== "summary" ||
        !("status" in summary) ||
        (summary.status !== "ok" && summary.status !== "partial")
    ) {
        throw new Error("Export incomplete: final summary is missing.");
    }
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = "memories.ndjson";
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 0);
    return summary.status;
}

export async function deleteMemory(memoryId: string): Promise<void> {
    await apiFetch(`${BASE}/${encodeURIComponent(memoryId)}`, { method: "DELETE" });
}

export async function forgetMemory(memoryId: string, reason: string): Promise<void> {
    await apiFetch(`${BASE}/forget/${encodeURIComponent(memoryId)}`, {
        method: "POST",
        body: JSON.stringify({ reason }),
    });
}

export async function listMemoryAuditLogs(
    options: {
        limit?: number;
        offset?: number;
        signal?: AbortSignal;
    } = {},
): Promise<Paginated<MemoryAuditLog>> {
    const search = paginationParams(options);
    return apiFetch(`${BASE}/audit?${search}`, { signal: options.signal });
}

export async function listMemoryHistory(
    memoryId: string,
    options: {
        limit?: number;
        offset?: number;
        signal?: AbortSignal;
    } = {},
): Promise<Paginated<MemoryAuditLog>> {
    const search = paginationParams(options);
    return apiFetch(`${BASE}/${encodeURIComponent(memoryId)}/history?${search}`, {
        signal: options.signal,
    });
}
