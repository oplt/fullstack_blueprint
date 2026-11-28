import { AdvancedSettings } from "../../components/ui/AdvancedSettings";
import { JsonBlock } from "../../components/JsonBlock";
import { KeyValueList } from "../../components/KeyValueList";
import { QueryErrorAlert } from "../../components/ui/QueryBoundary";
import { recordToKeyValueItems } from "../../components/jsonDisplay";
import { RunStatusBadge } from "../../components/RunStatus";
import { Skeleton } from "../../components/ui/skeleton";
import { formatDateTime } from "@/lib/formatters";
import type { AiEvaluationRun } from "./evaluationsApi";
import type { AiStudioModel } from "./useAiStudioView";

type Props = { model: AiStudioModel };

function evaluationRunSummary(run: AiEvaluationRun): string {
    if (run.status === "queued") return `Queued (${run.total_cases} cases)...`;
    if (run.status === "running") return `${run.attempted_cases}/${run.total_cases} attempts recorded`;
    if (!run.attempted_cases) return `No attempts recorded (${run.total_cases} planned cases)`;
    return [
        ...(run.attempted_cases !== run.total_cases ? [`${run.attempted_cases} attempts recorded for ${run.total_cases} planned cases`] : []),
        `${run.passed_cases}/${run.attempted_cases} passed`,
        `${run.successful_cases - run.passed_cases} assertion failures`,
        `${run.errored_cases} execution errors`,
        ...(run.cancelled_cases ? [`${run.cancelled_cases} interrupted`] : []),
        `average score ${run.average_score}`,
    ].join(", ");
}

export function EvaluationResults({ model }: Props) {
    const { selectedDatasetId, datasetCasesIsError, datasetCasesError, refetchDatasetCases, datasetCasesLoading, selectedDatasetCases, evaluationRunsIsError, evaluationRunsError, refetchEvaluationRuns, evaluationRunsLoading, evaluationRuns } = model;
    return (
        <>
                    {selectedDatasetId && datasetCasesIsError && (
                        <QueryErrorAlert
                            error={datasetCasesError}
                            fallback="Failed to load dataset cases."
                            onRetry={() => void refetchDatasetCases()}
                        />
                    )}
                    {selectedDatasetId && datasetCasesLoading ? (
                        <div className="flex flex-col gap-ui-xs">
                            {Array.from({ length: 2 }, (_, index) => (
                                <Skeleton key={index} className="h-24 w-full" />
                            ))}
                        </div>
                    ) : selectedDatasetCases.length > 0 ? (
                        <div className="flex flex-col gap-ui-xs">
                            {selectedDatasetCases.map((item) => (
                                <div key={item.id} className="rounded-md border border-border p-ui-sm">
                                    {recordToKeyValueItems(item.input_variables).length ? (
                                        <KeyValueList
                                            dense
                                            items={recordToKeyValueItems(item.input_variables)}
                                        />
                                    ) : (
                                        <p className="text-muted-foreground">
                                            No input variables
                                        </p>
                                    )}
                                    <AdvancedSettings title="Raw input variables" className="mt-1">
                                        <JsonBlock data={item.input_variables} />
                                    </AdvancedSettings>
                                    {item.expected_output_text && (
                                        <span className="text-muted-foreground">
                                            Expected: {item.expected_output_text}
                                        </span>
                                    )}
                                    {item.expected_chunk_ids.length > 0 && (
                                        <span className="text-muted-foreground">
                                            Expected chunks: {item.expected_chunk_ids.length}
                                        </span>
                                    )}
                                </div>
                            ))}
                        </div>
                    ) : null}
                    {evaluationRunsIsError && (
                        <QueryErrorAlert
                            error={evaluationRunsError}
                            fallback="Failed to load evaluation runs."
                            onRetry={() => void refetchEvaluationRuns()}
                        />
                    )}
                    {evaluationRunsLoading ? (
                        <div className="flex flex-col gap-ui-xs">
                            {Array.from({ length: 2 }, (_, index) => (
                                <Skeleton key={index} className="h-16 w-full" />
                            ))}
                        </div>
                    ) : evaluationRuns.length > 0 ? (
                        <div className="flex flex-col gap-ui-xs">
                            {evaluationRuns.map((run) => (
                                <div
                                    key={run.id}
                                    className="flex items-center justify-between gap-ui-sm rounded-lg border border-border p-ui-sm text-body-md">
                                    <span className="text-body-md text-muted-foreground">{formatDateTime(run.created_at)}</span>
                                    <span className="min-w-0 flex-1">{evaluationRunSummary(run)}</span>
                                    <RunStatusBadge status={run.status} />
                                </div>
                            ))}
                        </div>
                    ) : null}
        </>
    );
}
