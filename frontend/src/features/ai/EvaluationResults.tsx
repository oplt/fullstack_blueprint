import { Badge } from "@/components/ui/badge";
import { AdvancedSettings } from "../../components/ui/AdvancedSettings";
import { JsonBlock } from "../../components/JsonBlock";
import { KeyValueList } from "../../components/KeyValueList";
import { QueryErrorAlert } from "../../components/ui/QueryBoundary";
import { recordToKeyValueItems } from "../../components/jsonDisplay";
import { RunStatusBadge } from "../../components/RunStatus";
import { Skeleton } from "../../components/ui/skeleton";
import { PaginationControls } from "@/components/ui/pagination";
import { formatDateTime } from "@/lib/formatters";
import type { AiEvaluationRun } from "./evaluationsApi";
import type { AiStudioModel } from "./useAiStudioView";

type Props = { model: AiStudioModel };

function shouldShowEmptyCases(selectedId: string, hasError: boolean): boolean {
    return Boolean(selectedId) && !hasError;
}

function CasePagination({ model }: Props) {
    const page = model.casesPage;
    if (!page || page.total <= page.limit) return null;
    return (
        <PaginationControls
            count={page.total}
            page={model.casePage}
            rowsPerPage={page.limit}
            onPageChange={model.setCasePage}
        />
    );
}

function evaluationRunSummary(run: AiEvaluationRun): string {
    if (run.status === "queued") return `Queued (${run.total_cases} cases)...`;
    if (run.status === "running") return `${run.attempted_cases}/${run.total_cases} attempts recorded`;
    if (!run.attempted_cases) return `No attempts recorded (${run.total_cases} planned cases)`;
    return [
        ...(run.attempted_cases !== run.total_cases
            ? [`${run.attempted_cases} attempts recorded for ${run.total_cases} planned cases`]
            : []),
        `${run.passed_cases}/${run.attempted_cases} passed`,
        `${run.successful_cases - run.passed_cases} assertion failures`,
        `${run.errored_cases} execution errors`,
        ...(run.cancelled_cases ? [`${run.cancelled_cases} interrupted`] : []),
        `average score ${run.average_score}`,
    ].join(", ");
}

function EvaluationCaseList({ model }: Props) {
    const {
        selectedDatasetId,
        datasetCasesIsError,
        datasetCasesError,
        refetchDatasetCases,
        datasetCasesLoading,
        selectedDatasetCases,
    } = model;

    return (
        <section className="flex min-w-0 flex-col gap-2">
            <div className="flex flex-wrap items-center justify-between gap-2">
                <h4 className="text-sm/5 font-medium">Dataset cases</h4>
                <Badge variant="secondary">{model.casesPage?.total ?? selectedDatasetCases.length}</Badge>
            </div>
            {selectedDatasetId && datasetCasesIsError && (
                <QueryErrorAlert
                    error={datasetCasesError}
                    fallback="Failed to load dataset cases."
                    onRetry={() => void refetchDatasetCases()}
                />
            )}
            {selectedDatasetId && datasetCasesLoading ? (
                <div className="flex flex-col gap-2">
                    {Array.from({ length: 2 }, (_, index) => (
                        <Skeleton key={index} className="h-24 w-full" />
                    ))}
                </div>
            ) : selectedDatasetCases.length > 0 ? (
                <div className="flex flex-col gap-2">
                    {selectedDatasetCases.map((item) => (
                        <div key={item.id} className="flex min-w-0 flex-col gap-2 rounded-md border border-border p-3">
                            {recordToKeyValueItems(item.input_variables).length ? (
                                <KeyValueList dense items={recordToKeyValueItems(item.input_variables)} />
                            ) : (
                                <p className="text-muted-foreground">No input variables</p>
                            )}
                            <AdvancedSettings title="Raw input variables" className="mt-1">
                                <div className="pt-2">
                                    <JsonBlock data={item.input_variables} />
                                </div>
                            </AdvancedSettings>
                            {item.expected_output_text && (
                                <span className="break-words text-sm/5 text-muted-foreground">
                                    Expected: {item.expected_output_text}
                                </span>
                            )}
                            {item.expected_chunk_ids.length > 0 && (
                                <span className="text-sm/5 text-muted-foreground">
                                    Expected chunks: {item.expected_chunk_ids.length}
                                </span>
                            )}
                        </div>
                    ))}
                </div>
            ) : shouldShowEmptyCases(selectedDatasetId, datasetCasesIsError) ? (
                <p role="status" className="text-sm text-muted-foreground">
                    No cases in this dataset yet. Add one above to benchmark the prompt.
                </p>
            ) : null}
            <CasePagination model={model} />
        </section>
    );
}

function EvaluationRunList({ model }: Props) {
    const { evaluationRunsIsError, evaluationRunsError, refetchEvaluationRuns, evaluationRunsLoading, evaluationRuns } =
        model;

    return (
        <section className="flex min-w-0 flex-col gap-2">
            <div className="flex flex-wrap items-center justify-between gap-2">
                <h4 className="text-sm/5 font-medium">Recent evaluation runs</h4>
                <Badge variant="secondary">{model.evaluationRunsPage?.total ?? evaluationRuns.length}</Badge>
            </div>
            {evaluationRunsIsError && (
                <QueryErrorAlert
                    error={evaluationRunsError}
                    fallback="Failed to load evaluation runs."
                    onRetry={() => void refetchEvaluationRuns()}
                />
            )}
            {evaluationRunsLoading ? (
                <div className="flex flex-col gap-2">
                    {Array.from({ length: 2 }, (_, index) => (
                        <Skeleton key={index} className="h-16 w-full" />
                    ))}
                </div>
            ) : evaluationRuns.length > 0 ? (
                <div className="flex flex-col gap-2">
                    {evaluationRuns.map((run) => (
                        <div
                            key={run.id}
                            className="flex min-w-0 flex-col gap-2 rounded-lg border border-border p-3 text-sm/5 sm:flex-row sm:items-center sm:justify-between"
                        >
                            <span className="text-sm/5 text-muted-foreground">{formatDateTime(run.created_at)}</span>
                            <span className="min-w-0 flex-1 break-words">{evaluationRunSummary(run)}</span>
                            <span className="shrink-0">
                                <RunStatusBadge status={run.status} />
                            </span>
                        </div>
                    ))}
                </div>
            ) : (
                <p role="status" className="text-sm text-muted-foreground">
                    No evaluation runs yet. Select a dataset and prompt version to start one.
                </p>
            )}
            {model.evaluationRunsPage && model.evaluationRunsPage.total > model.evaluationRunsPage.limit && (
                <PaginationControls
                    count={model.evaluationRunsPage.total}
                    page={model.runPage}
                    rowsPerPage={model.evaluationRunsPage.limit}
                    onPageChange={model.setRunPage}
                />
            )}
        </section>
    );
}

export function EvaluationResults({ model }: Props) {
    return (
        <div className="flex min-w-0 flex-col gap-4">
            <EvaluationCaseList model={model} />
            <EvaluationRunList model={model} />
        </div>
    );
}
