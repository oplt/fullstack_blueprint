import { SectionCard } from "../../components/Section";
import { Stack } from "../../components/PageLayout";
import type { AiStudioModel } from "./useAiStudioView";
import { ReviewQueueSection } from "./ReviewQueueSection";
import { EvaluationDatasetBuilder } from "./EvaluationDatasetBuilder";

export function ReviewsEvaluationsPanel({ m }: { m: AiStudioModel }) {
    return (
        <SectionCard
            title="Reviews and evaluations"
            description="Route sensitive outputs through human approval and keep reusable benchmark datasets for prompt regression testing."
        >
            <Stack gap="lg">
                <ReviewQueueSection model={m} />
                <div className="min-w-0 border-t border-border pt-4">
                    <EvaluationDatasetBuilder model={m} />
                </div>
            </Stack>
        </SectionCard>
    );
}
