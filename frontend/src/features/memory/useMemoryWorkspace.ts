import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
    deleteMemory,
    forgetMemory,
    getMemory,
    listMemories,
    listMemoryAuditLogs,
    listMemoryHistory,
    searchMemories,
    type MemoryItem,
} from "@/features/memory/api";
import { queryKeys } from "../../lib/queryKeys";
import { notify } from "../../lib/notify";
import { getQueryErrorMessage } from "../../lib/queryErrors";
import { useProjectsQuery } from "../projects/hooks";

const PAGE_SIZE = 20;
export const MEMORY_LEVELS = ["session", "user", "agent", "project", "episodic"] as const;

type MemorySearchCriteria = {
    query: string;
    agentId: string;
    projectId?: string;
    memoryLevel?: string;
};

function useMemorySearch(scope: { agentId: string; projectId: string; memoryLevel: string }) {
    const [searchQuery, setSearchQuery] = useState("");
    const [searchCriteria, setSearchCriteria] = useState<MemorySearchCriteria | null>(null);
    const searchResultsQuery = useQuery({
        queryKey: queryKeys.memory.search(searchCriteria?.query ?? "", searchCriteria ?? {}),
        queryFn: ({ signal }) =>
            searchMemories(
                {
                    query: searchCriteria!.query,
                    agent_id: searchCriteria!.agentId || "default",
                    project_id: searchCriteria!.projectId,
                    memory_levels: searchCriteria!.memoryLevel ? [searchCriteria!.memoryLevel] : undefined,
                },
                { signal },
            ),
        enabled: Boolean(searchCriteria?.query.trim()),
    });
    const submitSearch = () => {
        const query = searchQuery.trim();
        if (!query) return;
        setSearchCriteria({
            query,
            agentId: scope.agentId || "default",
            projectId: scope.projectId || undefined,
            memoryLevel: scope.memoryLevel || undefined,
        });
    };
    const clearSearch = () => setSearchCriteria(null);
    const isSearching = Boolean(searchCriteria?.query.trim());
    return { searchQuery, setSearchQuery, searchCriteria, searchResultsQuery, submitSearch, clearSearch, isSearching };
}

export function useMemoryWorkspace() {
    const client = useQueryClient();
    const [projectId, setProjectId] = useState("");
    const [agentId, setAgentId] = useState("default");
    const [memoryLevel, setMemoryLevel] = useState("");
    const [offset, setOffset] = useState(0);
    const [selectedId, setSelectedId] = useState<string | null>(null);
    const [confirmDelete, setConfirmDelete] = useState<MemoryItem | null>(null);
    const [forgetReason, setForgetReason] = useState("user_requested");
    const [auditOffset, setAuditOffset] = useState(0);
    const [auditOpen, setAuditOpen] = useState(false);

    const { enabled: projectsEnabled, query: projectsQuery } = useProjectsQuery();
    const listParams = useMemo(
        () => ({
            memoryLevel: memoryLevel || undefined,
            projectId: projectId || undefined,
            agentId: agentId || "default",
            offset,
        }),
        [memoryLevel, projectId, agentId, offset],
    );
    const listQuery = useQuery({
        queryKey: queryKeys.memory.list(listParams),
        queryFn: ({ signal }) => listMemories({ ...listParams, limit: PAGE_SIZE, signal }),
    });
    const detailQuery = useQuery({
        queryKey: queryKeys.memory.detail(selectedId ?? ""),
        queryFn: ({ signal }) => getMemory(selectedId!, { signal }),
        enabled: Boolean(selectedId),
    });
    const auditQuery = useQuery({
        queryKey: queryKeys.memory.audit(auditOffset),
        queryFn: ({ signal }) => listMemoryAuditLogs({ limit: PAGE_SIZE, offset: auditOffset, signal }),
        enabled: auditOpen,
    });
    const historyQuery = useQuery({
        queryKey: queryKeys.memory.history(selectedId ?? "", 0),
        queryFn: ({ signal }) => listMemoryHistory(selectedId!, { limit: 10, signal }),
        enabled: Boolean(selectedId),
    });
    const { searchQuery, setSearchQuery, searchCriteria, searchResultsQuery, submitSearch, clearSearch, isSearching } =
        useMemorySearch({ agentId, projectId, memoryLevel });
    const deleteMutation = useMutation({
        mutationFn: async (vars: { item: MemoryItem; reason: string }) => {
            if (vars.reason.trim()) await forgetMemory(vars.item.id, vars.reason.trim());
            else await deleteMemory(vars.item.id);
        },
        onSuccess: async (_result, vars) => {
            setConfirmDelete(null);
            if (selectedId === vars.item.id) setSelectedId(null);
            await client.invalidateQueries({ queryKey: queryKeys.memory.all });
            notify({ message: "Memory forgotten.", severity: "success" });
        },
        onError: (error) =>
            notify({
                message: getQueryErrorMessage(error, "Forget failed."),
                severity: "error",
            }),
    });

    const displayItems = isSearching ? (searchResultsQuery.data ?? []) : (listQuery.data?.items ?? []);

    return {
        projectId,
        setProjectId,
        agentId,
        setAgentId,
        memoryLevel,
        setMemoryLevel,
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
        deleteMutation,
        pageSize: PAGE_SIZE,
    };
}
