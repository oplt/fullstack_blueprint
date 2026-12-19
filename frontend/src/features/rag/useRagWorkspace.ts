import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useMutation, useQueries, useQuery, useQueryClient } from "@tanstack/react-query";
import {
    askRag,
    deleteRagDocument,
    getRagDocument,
    getRagIngestionJob,
    indexRagDocument,
    listRagChunks,
    listRagDocuments,
    listRagQueries,
    uploadRagDocument,
    type RagAskResult,
    type RagIngestionJob,
} from "@/features/rag/api";
import { queryKeys } from "../../lib/queryKeys";
import { jobPollInterval } from "../../lib/queryTiming";
import { getQueryErrorMessage } from "../../lib/queryErrors";
import { notify } from "../../lib/notify";
import { indexingParamsFromChunkMeta, summarizeRagAsk } from "./ragEvaluationSummary";
import { useProjectsQuery } from "../projects/hooks";

export const PAGE_SIZE = 20;
const TERMINAL_JOB = new Set(["completed", "failed", "cancelled"]);

type RagTab = "documents" | "indexing" | "retrieval" | "evaluation" | "runs";

function jobPollIntervalFor(job?: RagIngestionJob): number | false {
    if (job && TERMINAL_JOB.has(job.status)) return false;
    const parsedCreatedAt = job?.created_at ? Date.parse(job.created_at) : Number.NaN;
    const createdAt = Number.isFinite(parsedCreatedAt) ? parsedCreatedAt : Date.now();
    return jobPollInterval(Math.max(0, Date.now() - createdAt));
}

export function useRagWorkspace(activeTab: RagTab, setTab: (tab: RagTab) => void) {
    const client = useQueryClient();
    const [projectId, setProjectId] = useState("");
    const [docOffset, setDocOffset] = useState(0);
    const [selectedDocumentId, setSelectedDocumentId] = useState<string | null>(null);
    const [chunkOffset, setChunkOffset] = useState(0);
    const [submittedJobIds, setSubmittedJobIds] = useState<string[]>([]);
    const [askQuery, setAskQuery] = useState("");
    const [askResult, setAskResult] = useState<RagAskResult | null>(null);
    const [historyOffset, setHistoryOffset] = useState(0);
    const notifiedJobs = useRef(new Set<string>());

    const { enabled: projectsEnabled, query: projectsQuery } = useProjectsQuery();

    const selectDocument = useCallback((documentId: string | null) => {
        setSelectedDocumentId(documentId);
        setChunkOffset(0);
        setAskResult(null);
    }, []);

    const selectProject = useCallback((nextProjectId: string) => {
        setProjectId(nextProjectId);
        setDocOffset(0);
        setSelectedDocumentId(null);
        setChunkOffset(0);
        setAskResult(null);
    }, []);

    const trackJob = useCallback((jobId: string) => {
        setSubmittedJobIds((current) => (current.includes(jobId) ? current : [...current, jobId]));
    }, []);

    const documentsQuery = useQuery({
        queryKey: queryKeys.rag.documents({
            projectId: projectId || undefined,
            limit: PAGE_SIZE,
            offset: docOffset,
        }),
        queryFn: ({ signal }) =>
            listRagDocuments({
                projectId: projectId || undefined,
                limit: PAGE_SIZE,
                offset: docOffset,
                signal,
            }),
    });

    const selectedDocumentQuery = useQuery({
        queryKey: queryKeys.rag.document(selectedDocumentId ?? ""),
        queryFn: ({ signal }) => getRagDocument(selectedDocumentId!, { signal }),
        enabled: Boolean(selectedDocumentId),
    });

    const chunksQuery = useQuery({
        queryKey: queryKeys.rag.chunks({
            documentId: selectedDocumentId ?? "",
            limit: PAGE_SIZE,
            offset: chunkOffset,
            contentMode: "snippet",
        }),
        queryFn: ({ signal }) =>
            listRagChunks(selectedDocumentId!, {
                limit: PAGE_SIZE,
                offset: chunkOffset,
                contentMode: "snippet",
                signal,
            }),
        enabled: Boolean(selectedDocumentId),
    });

    const jobQueries = useQueries({
        queries: submittedJobIds.map((jobId) => ({
            queryKey: queryKeys.rag.job(jobId),
            queryFn: ({ signal }: { signal: AbortSignal }) => getRagIngestionJob(jobId, { signal }),
            refetchInterval: (query: { state: { data?: RagIngestionJob } }) => jobPollIntervalFor(query.state.data),
            refetchIntervalInBackground: false,
        })),
    });

    const historyQuery = useQuery({
        enabled: activeTab === "runs",
        queryKey: queryKeys.rag.queries({ limit: PAGE_SIZE, offset: historyOffset }),
        queryFn: ({ signal }) => listRagQueries({ limit: PAGE_SIZE, offset: historyOffset, signal }),
    });

    const trackedJobs = useMemo(() => {
        const latestByDocument = new Map<string, RagIngestionJob>();
        for (const query of jobQueries) {
            if (query.data) latestByDocument.set(query.data.document_id, query.data);
        }
        return [...latestByDocument.values()].filter(
            (job) =>
                (!projectId || job.project_id === projectId) &&
                job.status !== "completed" &&
                job.status !== "cancelled",
        );
    }, [jobQueries, projectId]);

    const uploadMutation = useMutation({
        mutationFn: (vars: { file: File; projectId?: string }) => uploadRagDocument(vars.file, vars.projectId),
        onSuccess: async (result) => {
            trackJob(result.ingestion_job.id);
            selectDocument(result.document.id);
            await client.invalidateQueries({ queryKey: queryKeys.rag.documentsAll });
            notify({ message: "Upload accepted; indexing queued.", severity: "success" });
            setTab("indexing");
        },
        onError: (error) => notify({ message: getQueryErrorMessage(error, "Upload failed."), severity: "error" }),
    });

    const indexMutation = useMutation({
        mutationFn: (documentId: string) => indexRagDocument(documentId),
        onSuccess: (job) => {
            trackJob(job.id);
            notify({ message: "Re-index queued.", severity: "success" });
            setTab("indexing");
        },
        onError: (error) => notify({ message: getQueryErrorMessage(error, "Re-index failed."), severity: "error" }),
    });

    const deleteMutation = useMutation({
        mutationFn: (documentId: string) => deleteRagDocument(documentId),
        onSuccess: async (_result, documentId) => {
            if (selectedDocumentId === documentId) selectDocument(null);
            await client.invalidateQueries({ queryKey: queryKeys.rag.documentsAll });
            await client.invalidateQueries({ queryKey: queryKeys.rag.chunksAll });
            notify({ message: "Document deleted.", severity: "success" });
        },
        onError: (error) => notify({ message: getQueryErrorMessage(error, "Delete failed."), severity: "error" }),
    });

    const askMutation = useMutation({
        mutationFn: (vars: { query: string; projectId?: string; documentId?: string }) =>
            askRag({
                query: vars.query,
                project_id: vars.projectId,
                document_ids: vars.documentId ? [vars.documentId] : undefined,
            }),
        onSuccess: async (result) => {
            setAskResult(result);
            await client.invalidateQueries({ queryKey: queryKeys.rag.queriesAll });
        },
        onError: (error) => notify({ message: getQueryErrorMessage(error, "Ask failed."), severity: "error" }),
    });

    const documents = useMemo(() => documentsQuery.data?.items ?? [], [documentsQuery.data?.items]);
    const selectedDocument = selectedDocumentQuery.data ?? null;
    const indexingParams = useMemo(
        () => indexingParamsFromChunkMeta(chunksQuery.data?.items?.[0]?.metadata),
        [chunksQuery.data?.items],
    );
    const askEval = useMemo(() => (askResult ? summarizeRagAsk(askResult) : null), [askResult]);
    const projectNameById = useMemo(() => {
        const map = new Map<string, string>();
        for (const project of projectsQuery.data?.items ?? []) {
            map.set(project.id, project.name);
        }
        return map;
    }, [projectsQuery.data]);

    // Surface terminal-job notifications without touching React state in an effect.
    useEffect(() => {
        for (const query of jobQueries) {
            const job = query.data;
            if (!job || !TERMINAL_JOB.has(job.status) || notifiedJobs.current.has(job.id)) continue;
            notifiedJobs.current.add(job.id);
            void client.invalidateQueries({ queryKey: queryKeys.rag.documentsAll });
            void client.invalidateQueries({ queryKey: queryKeys.rag.chunksAll });
            if (job.status === "completed") {
                notify({ message: "Indexing completed.", severity: "success" });
            } else if (job.status === "failed") {
                notify({ message: job.error_message || "Indexing failed.", severity: "error" });
            }
        }
    }, [client, jobQueries]);

    return {
        projectId,
        selectProject,
        docOffset,
        setDocOffset,
        selectedDocumentId,
        selectDocument,
        chunkOffset,
        setChunkOffset,
        trackedJobs,
        askQuery,
        setAskQuery,
        askResult,
        historyOffset,
        setHistoryOffset,
        projectsEnabled,
        projectsQuery,
        documentsQuery,
        selectedDocumentQuery,
        chunksQuery,
        jobQueries,
        historyQuery,
        uploadMutation,
        indexMutation,
        deleteMutation,
        askMutation,
        documents,
        selectedDocument,
        indexingParams,
        askEval,
        projectNameById,
    };
}
