import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { FormField } from "@/components/ui/form-field";
import { FormGrid } from "@/components/ui/FormGrid";
import { AdvancedSettings } from "../../components/ui/AdvancedSettings";
import { ActionBar, Stack } from "../../components/PageLayout";
import { formatDateTime } from "@/lib/formatters";
import type { AiStudioModel } from "./useAiStudioView";

export function EvaluationDatasetSection({ model }: { model: AiStudioModel }) {
    const { datasets, selectedDatasetId, setSelectedDatasetId, datasetForm, setDatasetForm, createDatasetMutation } =
        model;
    const selectedDataset = datasets.find((dataset) => dataset.id === selectedDatasetId);

    return (
        <section className="flex min-w-0 flex-col gap-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
                <h3 className="text-base/6 font-semibold">Evaluation datasets</h3>
                <Badge variant="secondary">{datasets.length}</Badge>
            </div>
            <FormGrid columns="2">
                <FormField
                    as="select"
                    label="Selected dataset"
                    value={selectedDatasetId}
                    onChange={(event) => setSelectedDatasetId(event.currentTarget.value)}
                >
                    <option value="" disabled>
                        {datasets.length ? "Select a dataset" : "No datasets available"}
                    </option>
                    {datasets.map((dataset) => (
                        <option key={dataset.id} value={dataset.id}>
                            {dataset.name}
                        </option>
                    ))}
                </FormField>
            </FormGrid>
            {selectedDataset ? (
                <div className="flex min-w-0 flex-col gap-1 rounded-md border border-border bg-muted/20 p-3">
                    <p className="break-words text-sm/5 font-medium">{selectedDataset.name}</p>
                    {selectedDataset.description && (
                        <p className="whitespace-pre-wrap break-words text-sm text-muted-foreground">
                            {selectedDataset.description}
                        </p>
                    )}
                    <p className="text-xs/4 text-muted-foreground">
                        Updated {formatDateTime(selectedDataset.updated_at)}
                    </p>
                </div>
            ) : (
                <p className="text-sm text-muted-foreground">
                    Select a dataset to view its cases and run an evaluation.
                </p>
            )}
            <AdvancedSettings title="Create evaluation dataset">
                <Stack gap="sm" className="pt-2">
                    <FormGrid columns="2">
                        <FormField
                            label="Dataset name"
                            value={datasetForm.name}
                            onChange={(event) =>
                                setDatasetForm((current) => ({
                                    ...current,
                                    name: event.currentTarget.value,
                                }))
                            }
                        />
                        <FormField
                            label="Dataset description"
                            value={datasetForm.description}
                            onChange={(event) =>
                                setDatasetForm((current) => ({
                                    ...current,
                                    description: event.currentTarget.value,
                                }))
                            }
                        />
                    </FormGrid>
                    <ActionBar align="start">
                        <Button
                            variant="outline"
                            disabled={createDatasetMutation.isPending || !datasetForm.name.trim()}
                            onClick={() => createDatasetMutation.mutate(datasetForm)}
                            type="button"
                        >
                            {createDatasetMutation.isPending ? "Creating..." : "Create evaluation dataset"}
                        </Button>
                    </ActionBar>
                </Stack>
            </AdvancedSettings>
        </section>
    );
}
