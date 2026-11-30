import { Stack } from "../../components/PageLayout";
import type { AiStudioModel } from "./useAiStudioView";
import { EvaluationDatasetSection } from "./EvaluationDatasetSection";
import { EvaluationCaseEditor } from "./EvaluationCaseEditor";
import { EvaluationExecutionSection } from "./EvaluationExecutionSection";

export function EvaluationDatasetBuilder({ model }: { model: AiStudioModel }) {
    return (
        <Stack gap="lg">
            <EvaluationDatasetSection model={model} />
            <EvaluationCaseEditor model={model} />
            <EvaluationExecutionSection model={model} />
        </Stack>
    );
}
