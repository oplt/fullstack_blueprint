import { AdvancedSettings } from "../../components/ui/AdvancedSettings";
import { RagCitationList } from "./RagCitationList";
import { RagDegradedNotice } from "./RagDegradedNotice";
import { MetricGrid } from "../../components/Metrics";
import { RagMetricTile as MetricTile } from "./RagMetricTile";
import { formatCoverage } from "./ragEvaluationSummary";
import type { useRagWorkspace } from "./useRagWorkspace";

type Props = { workspace: ReturnType<typeof useRagWorkspace> };

function AnswerText({ text }: { text: string }) {
    const long = text.length > 600;
    return (
        <>
            <p
                className={
                    long
                        ? "line-clamp-4 whitespace-pre-wrap break-words text-sm/5"
                        : "whitespace-pre-wrap break-words text-sm/5"
                }
            >
                {text}
            </p>
            {long && (
                <AdvancedSettings title="Full answer">
                    <p className="whitespace-pre-wrap break-words pt-2 text-sm/5">{text}</p>
                </AdvancedSettings>
            )}
        </>
    );
}

export function RagEvaluationAnswer({ workspace }: Props) {
    if (workspace.askMutation.isPending) return <p role="status">Checking citations…</p>;
    if (!workspace.askResult || !workspace.askEval) return null;
    return (
        <div className="flex min-w-0 flex-col gap-3">
            <MetricGrid columns={4}>
                <MetricTile
                    label="Retrieved chunks"
                    value={workspace.askEval.retrievedCount}
                    helpTermId="top_k_retrieval"
                />
                <MetricTile label="Citations" value={workspace.askEval.citationCount} helpTermId="grounding" />
                <MetricTile
                    label="Citation coverage"
                    value={formatCoverage(workspace.askEval.citationCoverage)}
                    helpTermId="citation_coverage"
                    description="Cited ÷ retrieved"
                />
                <MetricTile
                    label="Documents cited"
                    value={workspace.askEval.distinctDocuments}
                    description={
                        workspace.askEval.meanCitationScore != null
                            ? `Mean score ${workspace.askEval.meanCitationScore.toFixed(3)}`
                            : undefined
                    }
                />
            </MetricGrid>

            {workspace.askEval.groundingNotes.map((note) => (
                <div key={note} role="alert" className="rounded-lg border border-border p-3 text-sm/5">
                    {note}
                </div>
            ))}

            <RagDegradedNotice result={workspace.askResult} />

            <div className="flex min-w-0 flex-col gap-1">
                <p className="font-medium">Answer</p>
                {workspace.askResult.citation_validation_status === "valid" && (
                    <p role="status">Citations checked against source text.</p>
                )}
                {workspace.askResult.claims?.length ? (
                    <ul className="grid gap-2">
                        {workspace.askResult.claims.map((claim, index) => (
                            <li key={`${index}:${claim.text}`} className="whitespace-pre-wrap break-words">
                                {claim.text}{" "}
                                {claim.citation_numbers.map((number) => (
                                    <a key={number} href={`#rag-citation-${number}`}>
                                        [{number}]
                                    </a>
                                ))}
                            </li>
                        ))}
                    </ul>
                ) : (
                    <AnswerText text={workspace.askResult.answer} />
                )}
                <span className="text-muted-foreground">
                    {workspace.askResult.model_name} · {workspace.askResult.latency_ms} ms
                </span>
            </div>

            <RagCitationList result={workspace.askResult} />
        </div>
    );
}
