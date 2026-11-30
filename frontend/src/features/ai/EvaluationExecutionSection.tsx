import { Button } from "@/components/ui/button";
import { FormField } from "@/components/ui/form-field";
import { FormGrid } from "@/components/ui/FormGrid";
import { ActionBar } from "../../components/PageLayout";
import { EvaluationResults } from "./EvaluationResults";
import type { AiStudioModel } from "./useAiStudioView";

export function EvaluationExecutionSection({ model }: { model: AiStudioModel }) {
    const { runForm, setRunForm, selectedTemplateVersions, runEvaluationMutation, selectedDatasetId } = model;

    return (
        <section className="flex min-w-0 flex-col gap-3 border-t border-border pt-4">
            <h3 className="text-base/6 font-semibold">Evaluation execution</h3>
            <FormGrid columns="2">
                <FormField
                    as="select"
                    label="Prompt version for evaluation"
                    value={runForm.prompt_version_id}
                    onChange={(event) =>
                        setRunForm((current) => ({
                            ...current,
                            prompt_version_id: event.currentTarget.value,
                        }))
                    }
                >
                    <option value="" disabled>
                        {selectedTemplateVersions.length ? "Select a prompt version" : "No prompt versions available"}
                    </option>
                    {selectedTemplateVersions.map((version) => (
                        <option key={version.id} value={version.id}>
                            v{version.version_number} • {version.model_name}
                        </option>
                    ))}
                </FormField>
            </FormGrid>
            <ActionBar align="start">
                <Button
                    variant="default"
                    disabled={runEvaluationMutation.isPending || !selectedDatasetId || !runForm.prompt_version_id}
                    onClick={() =>
                        runEvaluationMutation.mutate({
                            datasetId: selectedDatasetId,
                            promptVersionId: runForm.prompt_version_id,
                        })
                    }
                    type="button"
                >
                    {runEvaluationMutation.isPending ? "Starting..." : "Run evaluation"}
                </Button>
            </ActionBar>
            <EvaluationResults model={model} />
        </section>
    );
}
