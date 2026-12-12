import type { AiEvaluationRunResponse } from "@/lib/generated/types";
import { apiFetch, paginationParams, type ApiRequestOptions, type Paginated } from "@/lib/api";

export type AiEvaluationDataset = {
    id: string;
    name: string;
    description: string | null;
    created_at: string;
    updated_at: string;
};

export type AiEvaluationCase = {
    id: string;
    dataset_id: string;
    input_variables: Record<string, unknown>;
    retrieval_query: string | null;
    document_ids: string[];
    expected_chunk_ids: string[];
    expected_output_text: string | null;
    expected_output_json: Record<string, unknown> | null;
    notes: string | null;
    created_at: string;
};

export type AiEvaluationRun = AiEvaluationRunResponse;
export type AiEvaluationRunStatus = AiEvaluationRun["status"];

export async function createAiDataset(payload: { name: string; description?: string }): Promise<AiEvaluationDataset> {
    return apiFetch("/ai/evaluation-datasets", {
        method: "POST",
        body: JSON.stringify(payload),
    });
}

export function listAiDatasetCases(
    datasetId: string,
    page: number,
    options?: ApiRequestOptions,
): Promise<Paginated<AiEvaluationCase>> {
    return apiFetch(
        `/ai/evaluation-datasets/${datasetId}/cases?${paginationParams({ limit: 50, offset: page * 50 })}`,
        options,
    );
}

export async function createAiDatasetCase(
    datasetId: string,
    payload: {
        input_variables: Record<string, unknown>;
        retrieval_query?: string | null;
        document_ids?: string[];
        expected_chunk_ids?: string[];
        expected_output_text?: string | null;
        expected_output_json?: Record<string, unknown> | null;
        notes?: string | null;
    },
): Promise<AiEvaluationCase> {
    return apiFetch(`/ai/evaluation-datasets/${datasetId}/cases`, {
        method: "POST",
        body: JSON.stringify(payload),
    });
}

export function listAiEvaluationRuns(page: number, options?: ApiRequestOptions): Promise<Paginated<AiEvaluationRun>> {
    return apiFetch(`/ai/evaluation-runs?${paginationParams({ limit: 50, offset: page * 50 })}`, options);
}

export async function runAiEvaluation(datasetId: string, promptVersionId: string): Promise<AiEvaluationRun> {
    return apiFetch(`/ai/evaluation-datasets/${datasetId}/run`, {
        method: "POST",
        body: JSON.stringify({ prompt_version_id: promptVersionId }),
    });
}
