import { notify } from "../../lib/notify";
import { useQuery } from "@tanstack/react-query";
import { getAiOverview, type AiOverview } from "@/features/ai/overviewApi";
import { listAiDatasetCases, listAiEvaluationRuns } from "@/features/ai/evaluationsApi";
import { listAiReviews } from "@/features/ai/reviewsApi";
import { listPromptVersions } from "@/features/ai/promptsApi";
import { queryKeys } from "../../lib/queryKeys";
import { QUERY_STALE_TIMES } from "../../lib/queryTiming";
import { useAiStudioForms } from "./useAiStudioForms";
import { evaluationRunsPollInterval } from "./studioUtils";
import { useAiPromptAssetMutations } from "./useAiPromptAssetMutations";
import { useAiRunEvaluationMutations } from "./useAiRunEvaluationMutations";
const EMPTY_OVERVIEW: AiOverview = {
    providers: [],
    prompt_templates: [],
    recent_runs: [],
    documents: [],
    datasets: [],
};

export function useAiStudioView() {
    const forms = useAiStudioForms();
    const { selectedTemplateId, selectedDatasetId } = forms;
    const {
        data: overview,
        isLoading,
        isError,
        error,
        refetch,
    } = useQuery({
        queryKey: queryKeys.ai.overview,
        queryFn: ({ signal }) => getAiOverview({ signal }),
        staleTime: QUERY_STALE_TIMES.aiOverview,
    });
    const {
        data: reviews = [],
        isLoading: reviewsLoading,
        isError: reviewsIsError,
        error: reviewsError,
        refetch: refetchReviews,
    } = useQuery({
        queryKey: queryKeys.ai.reviews,
        queryFn: ({ signal }) => listAiReviews({ signal }),
        staleTime: QUERY_STALE_TIMES.aiReviews,
    });
    const {
        data: evaluationRuns = [],
        isLoading: evaluationRunsLoading,
        isError: evaluationRunsIsError,
        error: evaluationRunsError,
        refetch: refetchEvaluationRuns,
    } = useQuery({
        queryKey: queryKeys.ai.evaluationRuns,
        queryFn: ({ signal }) => listAiEvaluationRuns({ signal }),
        staleTime: QUERY_STALE_TIMES.aiEvaluationRuns,
        refetchInterval: (query) => evaluationRunsPollInterval(query.state.data),
        refetchIntervalInBackground: false,
    });

    const overviewData = overview ?? EMPTY_OVERVIEW;
    const promptTemplates = overviewData.prompt_templates;
    const documents = overviewData.documents;
    const datasets = overviewData.datasets;
    const recentRuns = overviewData.recent_runs;
    const providers = overviewData.providers;

    const {
        data: selectedTemplateVersions = [],
        isLoading: versionsLoading,
        isError: versionsIsError,
        error: versionsError,
        refetch: refetchVersions,
    } = useQuery({
        queryKey: queryKeys.ai.promptVersions(selectedTemplateId),
        queryFn: ({ signal }) => listPromptVersions(selectedTemplateId, { signal }),
        enabled: selectedTemplateId.length > 0,
        staleTime: QUERY_STALE_TIMES.aiPromptVersions,
    });
    const {
        data: selectedDatasetCases = [],
        isLoading: datasetCasesLoading,
        isError: datasetCasesIsError,
        error: datasetCasesError,
        refetch: refetchDatasetCases,
    } = useQuery({
        queryKey: queryKeys.ai.datasetCases(selectedDatasetId),
        queryFn: ({ signal }) => listAiDatasetCases(selectedDatasetId, { signal }),
        enabled: selectedDatasetId.length > 0,
        staleTime: QUERY_STALE_TIMES.aiDatasetCases,
    });

    const templateKeyOptions = promptTemplates.map((template) => ({
        id: template.id,
        key: template.key,
        name: template.name,
    }));

    const promptAssetMutations = useAiPromptAssetMutations(forms);
    const runEvaluationMutations = useAiRunEvaluationMutations(forms);

    return {
        overview,
        isLoading,
        isError,
        error,
        refetch,
        reviews,
        reviewsLoading,
        reviewsIsError,
        reviewsError,
        refetchReviews,
        evaluationRuns,
        evaluationRunsLoading,
        evaluationRunsIsError,
        evaluationRunsError,
        refetchEvaluationRuns,
        ...forms,
        promptTemplates,
        documents,
        datasets,
        recentRuns,
        providers,
        selectedTemplateVersions,
        versionsLoading,
        versionsIsError,
        versionsError,
        refetchVersions,
        selectedDatasetCases,
        datasetCasesLoading,
        datasetCasesIsError,
        datasetCasesError,
        refetchDatasetCases,
        templateKeyOptions,
        ...promptAssetMutations,
        ...runEvaluationMutations,
        notify,
    };
}
export type AiStudioModel = ReturnType<typeof useAiStudioView>;
