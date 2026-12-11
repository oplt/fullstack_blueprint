import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
    deleteMemory,
    forgetMemory,
    getMemory,
    listMemories,
    listMemoryAuditLogs,
    listMemoryHistory,
    listMemoryVersions,
    searchMemories,
    reviewMemory,
    correctMemory,
    correctionErrorMessage,
    downloadMemoryExport,
    memoryReference,
    type MemoryItem,
} from "@/features/memory/api";
import { queryKeys } from "../../lib/queryKeys";
import { notify } from "../../lib/notify";
import { getQueryErrorMessage } from "../../lib/queryErrors";
import { useProjectsQuery } from "../projects/hooks";
import { useAuth } from "../identity/useAuth";

const PAGE_SIZE = 20;
export const MEMORY_LEVELS = ["session", "user", "agent", "project", "episodic"] as const;
function containsActorId(value: unknown, actorId: string): boolean {
    if (!actorId) return false;
    if (typeof value === "string") return value === actorId;
    if (Array.isArray(value)) return value.some((entry) => containsActorId(entry, actorId));
    if (value && typeof value === "object")
        return Object.values(value).some((entry) => containsActorId(entry, actorId));
    return false;
}

type MemorySearchCriteria = {
    query: string;
    agentId: string;
    projectId?: string;
    memoryLevel?: string;
    runId: string;
    status: string;
    actorId: string;
};

type SearchScope = Omit<MemorySearchCriteria, "query">;
function scopeKey(scope: SearchScope) {
    return JSON.stringify([
        scope.agentId || "default",
        scope.projectId || "",
        scope.memoryLevel || "",
        scope.runId,
        scope.status,
        scope.actorId,
    ]);
}
function canSearch(scope: SearchScope) {
    return (
        scope.status === "active" &&
        (scope.memoryLevel !== "session" || Boolean(scope.runId)) &&
        (scope.memoryLevel !== "project" || Boolean(scope.projectId))
    );
}

function useMemoryList(scope: SearchScope, offset: number) {
    const listParams = useMemo(
        () => ({
            memoryLevel: scope.memoryLevel || undefined,
            projectId: scope.projectId || undefined,
            agentId: scope.agentId || undefined,
            runId: scope.runId || undefined,
            status: scope.status,
            actorId: scope.actorId,
            offset,
        }),
        [scope.memoryLevel, scope.projectId, scope.agentId, scope.runId, scope.status, scope.actorId, offset],
    );
    return useQuery({
        queryKey: queryKeys.memory.list(listParams),
        queryFn: ({ signal }) => listMemories({ ...listParams, limit: PAGE_SIZE, signal }),
        enabled: Boolean(scope.actorId),
    });
}

function displayedItems(searching: boolean, search?: MemoryItem[], list?: MemoryItem[]) {
    return searching ? (search ?? []) : (list ?? []);
}

function useMemoryRecords(actorId: string, selectedId: string | null, auditOffset: number, auditOpen: boolean) {
    const detailQuery = useQuery({
        queryKey: queryKeys.memory.detail(selectedId ?? "", actorId),
        queryFn: ({ signal }) => getMemory(selectedId!, { signal }),
        enabled: Boolean(actorId && selectedId),
    });
    const auditQuery = useQuery({
        queryKey: queryKeys.memory.audit(auditOffset, actorId),
        queryFn: ({ signal }) => listMemoryAuditLogs({ limit: PAGE_SIZE, offset: auditOffset, signal }),
        enabled: Boolean(actorId && auditOpen),
    });
    const historyQuery = useQuery({
        queryKey: queryKeys.memory.history(selectedId ?? "", 0, actorId),
        queryFn: ({ signal }) => listMemoryHistory(selectedId!, { limit: 10, signal }),
        enabled: Boolean(actorId && selectedId),
    });
    const versionsQuery = useQuery({
        queryKey: queryKeys.memory.versions(selectedId ?? "", actorId),
        queryFn: ({ signal }) => listMemoryVersions(selectedId!, { signal }),
        enabled: Boolean(actorId && selectedId),
    });
    return { detailQuery, auditQuery, historyQuery, versionsQuery };
}

function useMemorySearch(scope: {
    agentId: string;
    projectId: string;
    memoryLevel: string;
    runId: string;
    status: string;
    actorId: string;
}) {
    const [searchQuery, setSearchQuery] = useState("");
    const [searchCriteria, setSearchCriteria] = useState<MemorySearchCriteria | null>(null);
    const matchesScope = searchCriteria && scopeKey(searchCriteria) === scopeKey(scope);
    const effectiveCriteria = matchesScope ? searchCriteria : null;
    const searchResultsQuery = useQuery({
        queryKey: queryKeys.memory.search(
            effectiveCriteria?.query ?? "",
            effectiveCriteria ?? { actorId: scope.actorId },
        ),
        queryFn: ({ signal }) =>
            searchMemories(
                {
                    query: searchCriteria!.query,
                    agent_id: searchCriteria!.agentId || "default",
                    project_id: searchCriteria!.projectId,
                    run_id: searchCriteria!.runId || undefined,
                    memory_levels: searchCriteria!.memoryLevel ? [searchCriteria!.memoryLevel] : undefined,
                },
                { signal },
            ),
        enabled: Boolean(scope.actorId && effectiveCriteria?.query.trim()),
    });
    const submitSearch = () => {
        const query = searchQuery.trim();
        if (!query || !canSearch(scope)) return;
        setSearchCriteria({
            query,
            agentId: scope.agentId || "default",
            projectId: scope.projectId || undefined,
            memoryLevel: scope.memoryLevel || undefined,
            runId: scope.runId,
            status: scope.status,
            actorId: scope.actorId,
        });
    };
    const clearSearch = () => setSearchCriteria(null);
    const isSearching = Boolean(effectiveCriteria?.query.trim());
    return { searchQuery, setSearchQuery, searchCriteria, searchResultsQuery, submitSearch, clearSearch, isSearching };
}

export function useMemoryWorkspace() {
    const client = useQueryClient();
    const actorId = useAuth().currentUser?.id ?? "";
    const invalidateActorMemory = () =>
        client.invalidateQueries({
            queryKey: queryKeys.memory.all,
            predicate: (query) => containsActorId(query.queryKey, actorId),
        });
    const [projectId, setProjectId] = useState("");
    const [agentId, setAgentId] = useState("");
    const [runId, setRunId] = useState("");
    const [status, setStatus] = useState("active");
    const [memoryLevel, setMemoryLevel] = useState("");
    const [offset, setOffset] = useState(0);
    const [selection, setSelection] = useState<{ actorId: string; id: string | null }>({ actorId, id: null });
    const selectedId = selection.actorId === actorId ? selection.id : null;
    const setSelectedId = (id: string | null) => setSelection({ actorId, id });
    const [deleteTarget, setConfirmDelete] = useState<MemoryItem | null>(null);
    const confirmDelete = deleteTarget?.metadata.user_id === actorId ? deleteTarget : null;
    const [forgetReason, setForgetReason] = useState("user_requested");
    const [auditOffset, setAuditOffset] = useState(0);
    const [auditOpen, setAuditOpen] = useState(false);

    const { enabled: projectsEnabled, query: projectsQuery } = useProjectsQuery();
    const listQuery = useMemoryList({ memoryLevel, projectId, agentId, runId, status, actorId }, offset);
    const { detailQuery, auditQuery, historyQuery, versionsQuery } = useMemoryRecords(
        actorId,
        selectedId,
        auditOffset,
        auditOpen,
    );
    const { searchQuery, setSearchQuery, searchCriteria, searchResultsQuery, submitSearch, clearSearch, isSearching } =
        useMemorySearch({ agentId, projectId, memoryLevel, runId, status, actorId });
    const deleteMutation = useMutation({
        mutationFn: async (vars: { item: MemoryItem; reason: string }) => {
            if (vars.reason.trim()) await forgetMemory(memoryReference(vars.item), vars.reason.trim());
            else await deleteMemory(memoryReference(vars.item));
        },
        onSuccess: async (_result, vars) => {
            setConfirmDelete(null);
            if (selectedId === memoryReference(vars.item)) setSelectedId(null);
            notify({
                message: "Memory forgotten. Remote provider deletion may still be pending.",
                severity: "success",
            });
        },
        onError: (error) =>
            notify({
                message: getQueryErrorMessage(error, "Forget failed."),
                severity: "error",
            }),
        onSettled: () => invalidateActorMemory(),
    });

    const reviewMutation = useMutation({
        mutationFn: (vars: { item: MemoryItem; action: "confirm" | "reject" }) => reviewMemory(vars.item, vars.action),
        onSuccess: (item) => {
            setSelectedId(memoryReference(item));
            notify({
                message: item.status === "active" ? "Memory confirmed." : "Proposal rejected.",
                severity: "success",
            });
        },
        onError: (error) =>
            notify({
                message: getQueryErrorMessage(error, "Review failed. Refresh before retrying."),
                severity: "error",
            }),
        onSettled: () => invalidateActorMemory(),
    });
    const correctionMutation = useMutation({
        mutationFn: (vars: { item: MemoryItem; content: string; reason: string }) =>
            correctMemory(vars.item, vars.content, vars.reason),
        onSuccess: (result) => {
            if (!result.accepted) {
                notify({
                    message: correctionErrorMessage(result.rejection_reason),
                    severity: "error",
                });
                return;
            }
            const reference = result.registry_id ? `registry:${result.registry_id}` : result.memory_id;
            if (!reference) {
                notify({ message: "Correction was not saved.", severity: "error" });
                return;
            }
            setSelectedId(reference);
            notify({ message: "Correction saved.", severity: "success" });
        },
        onError: (error) => notify({ message: getQueryErrorMessage(error, "Correction failed."), severity: "error" }),
        onSettled: () => invalidateActorMemory(),
    });
    const exportMutation = useMutation({
        mutationFn: downloadMemoryExport,
        onSuccess: (result) =>
            notify({
                message:
                    result === "partial"
                        ? "Partial export downloaded. Some retained content is unavailable; see the export summary."
                        : "Export downloaded.",
                severity: result === "partial" ? "warning" : "success",
            }),
        onError: (error) => notify({ message: getQueryErrorMessage(error, "Export failed."), severity: "error" }),
    });

    const displayItems = displayedItems(isSearching, searchResultsQuery.data?.items, listQuery.data?.items);

    return {
        projectId,
        setProjectId,
        agentId,
        setAgentId,
        memoryLevel,
        setMemoryLevel,
        runId,
        setRunId,
        status,
        setStatus,
        reviewMutation,
        correctionMutation,
        exportMutation,
        offset,
        setOffset,
        searchQuery,
        setSearchQuery,
        searchCriteria,
        submitSearch,
        clearSearch,
        isSearching,
        searchResultsQuery,
        displayItems,
        selectedId,
        setSelectedId,
        confirmDelete,
        setConfirmDelete,
        forgetReason,
        setForgetReason,
        auditOffset,
        setAuditOffset,
        auditOpen,
        setAuditOpen,
        projectsEnabled,
        projectsQuery,
        projects: projectsQuery.data?.items ?? [],
        listQuery,
        detailQuery,
        auditQuery,
        historyQuery,
        versionsQuery,
        deleteMutation,
        pageSize: PAGE_SIZE,
    };
}
