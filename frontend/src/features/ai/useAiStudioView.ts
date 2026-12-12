import { notify } from "../../lib/notify";
import { useState } from "react";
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

function pageForSelection(selection: { id: string; page: number }, selectedId: string): number {
    return selection.id === selectedId ? selection.page : 0;
}

export function useAiStudioView() {
    const [reviewPage, setReviewPage] = useState(0);
    const [runPage, setRunPage] = useState(0);
    const [versionSelection, setVersionSelection] = useState({ id: "", page: 0 });
    const [caseSelection, setCaseSelection] = useState({ id: "", page: 0 });
    const forms = useAiStudioForms();
    const { selectedTemplateId, selectedDatasetId } = forms;
    const versionPage = pageForSelection(versionSelection, selectedTemplateId);
    const casePage = pageForSelection(caseSelection, selectedDatasetId);
    const setVersionPage = (page: number) => setVersionSelection({ id: selectedTemplateId, page });
    const setCasePage = (page: number) => setCaseSelection({ id: selectedDatasetId, page });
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
        data: reviewsPage,
        isLoading: reviewsLoading,
        isError: reviewsIsError,
        error: reviewsError,
        refetch: refetchReviews,
    } = useQuery({
        queryKey: [...queryKeys.ai.reviews, reviewPage],
        queryFn: ({ signal }) => listAiReviews(reviewPage, { signal }),
        staleTime: QUERY_STALE_TIMES.aiReviews,
    });
    const {
        data: evaluationRunsPage,
        isLoading: evaluationRunsLoading,
        isError: evaluationRunsIsError,
        error: evaluationRunsError,
        refetch: refetchEvaluationRuns,
    } = useQuery({
        queryKey: [...queryKeys.ai.evaluationRuns, runPage],
        queryFn: ({ signal }) => listAiEvaluationRuns(runPage, { signal }),
        staleTime: QUERY_STALE_TIMES.aiEvaluationRuns,
        refetchInterval: (query) => evaluationRunsPollInterval(query.state.data?.items),
        refetchIntervalInBackground: false,
    });

    const overviewData = overview ?? EMPTY_OVERVIEW;
    const promptTemplates = overviewData.prompt_templates;
    const documents = overviewData.documents;
    const datasets = overviewData.datasets;
    const recentRuns = overviewData.recent_runs;
    const providers = overviewData.providers;

    const {
        data: versionsPage,
        isLoading: versionsLoading,
        isError: versionsIsError,
        error: versionsError,
        refetch: refetchVersions,
    } = useQuery({
        queryKey: [...queryKeys.ai.promptVersions(selectedTemplateId), versionPage],
        queryFn: ({ signal }) => listPromptVersions(selectedTemplateId, versionPage, { signal }),
        enabled: selectedTemplateId.length > 0,
        staleTime: QUERY_STALE_TIMES.aiPromptVersions,
    });
    const {
        data: casesPage,
        isLoading: datasetCasesLoading,
        isError: datasetCasesIsError,
        error: datasetCasesError,
        refetch: refetchDatasetCases,
    } = useQuery({
        queryKey: [...queryKeys.ai.datasetCases(selectedDatasetId), casePage],
        queryFn: ({ signal }) => listAiDatasetCases(selectedDatasetId, casePage, { signal }),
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

    const reviews = reviewsPage?.items ?? [];
    const evaluationRuns = evaluationRunsPage?.items ?? [];
    const selectedTemplateVersions = versionsPage?.items ?? [];
    const selectedDatasetCases = casesPage?.items ?? [];

    return {
        overview,
        isLoading,
        isError,
        error,
        refetch,
        reviews,
        reviewsPage,
        reviewPage,
        setReviewPage,
        reviewsLoading,
        reviewsIsError,
        reviewsError,
        refetchReviews,
        evaluationRuns,
        evaluationRunsPage,
        runPage,
        setRunPage,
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
        versionsPage,
        versionPage,
        setVersionPage,
        versionsLoading,
        versionsIsError,
        versionsError,
        refetchVersions,
        selectedDatasetCases,
        casesPage,
        casePage,
        setCasePage,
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
