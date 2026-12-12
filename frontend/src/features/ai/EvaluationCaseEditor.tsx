import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { FormField } from "@/components/ui/form-field";
import { FormGrid } from "@/components/ui/FormGrid";
import { AdvancedSettings } from "../../components/ui/AdvancedSettings";
import { ActionBar, Stack } from "../../components/PageLayout";
import { datasetCaseDraftSchema, firstSchemaError, parseJsonObject } from "./studioUtils";
import { getQueryErrorMessage } from "../../lib/queryErrors";
import type { AiStudioModel } from "./useAiStudioView";

export function EvaluationCaseEditor({ model }: { model: AiStudioModel }) {
    const {
        datasetCaseForm,
        setDatasetCaseForm,
        createDatasetCaseMutation,
        selectedDatasetId,
        selectedDatasetCases,
        documents,
        selectedEvaluationDocumentIds,
        toggleEvaluationDocument,
        notify,
    } = model;

    const handleCreateCase = () => {
        if (!selectedDatasetId) {
            notify({ message: "Select an evaluation dataset first.", severity: "error" });
            return;
        }
        const result = datasetCaseDraftSchema.safeParse(datasetCaseForm);
        if (!result.success) {
            notify({ message: firstSchemaError(result), severity: "error" });
            return;
        }
        try {
            createDatasetCaseMutation.mutate({
                datasetId: selectedDatasetId,
                payload: {
                    input_variables: parseJsonObject(result.data.input_variables_json),
                    retrieval_query: result.data.retrieval_query || null,
                    document_ids: selectedEvaluationDocumentIds,
                    expected_chunk_ids: result.data.expected_chunk_ids
                        .split(",")
                        .map((id) => id.trim())
                        .filter(Boolean),
                    expected_output_text: result.data.expected_output_text || null,
                    expected_output_json: result.data.expected_output_json.trim()
                        ? parseJsonObject(result.data.expected_output_json)
                        : null,
                    notes: result.data.notes || null,
                },
            });
        } catch (error) {
            notify({
                message: getQueryErrorMessage(error, "Invalid dataset case JSON."),
                severity: "error",
            });
        }
    };

    return (
        <section className="flex min-w-0 flex-col gap-3 border-t border-border pt-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
                <h3 className="text-base/6 font-semibold">Evaluation cases</h3>
                <Badge variant="secondary">{model.casesPage?.total ?? selectedDatasetCases.length}</Badge>
            </div>
            <AdvancedSettings title="Add evaluation case">
                <Stack gap="sm" className="pt-2">
                    <FormGrid columns="2">
                        <FormField
                            label="Retrieval query"
                            value={datasetCaseForm.retrieval_query}
                            onChange={(event) =>
                                setDatasetCaseForm((current) => ({
                                    ...current,
                                    retrieval_query: event.currentTarget.value,
                                }))
                            }
                        />
                        <FormField
                            label="Expected chunk IDs"
                            description="Comma-separated chunk IDs used to calculate citation hit rate."
                            value={datasetCaseForm.expected_chunk_ids}
                            onChange={(event) =>
                                setDatasetCaseForm((current) => ({
                                    ...current,
                                    expected_chunk_ids: event.currentTarget.value,
                                }))
                            }
                        />
                    </FormGrid>
                    <FormField
                        label="Case input variables JSON"
                        description="JSON object passed to the prompt as variables."
                        value={datasetCaseForm.input_variables_json}
                        onChange={(event) =>
                            setDatasetCaseForm((current) => ({
                                ...current,
                                input_variables_json: event.currentTarget.value,
                            }))
                        }
                        as="textarea"
                        rows={5}
                        spellCheck={false}
                        className="font-mono text-sm/5"
                    />
                    <fieldset className="flex min-w-0 flex-col gap-2">
                        <legend className="text-sm/5 font-medium">Document context</legend>
                        <p className="text-sm text-muted-foreground">
                            Select documents that should be available as retrieval context.
                        </p>
                        {documents.length > 0 ? (
                            <div className="flex flex-wrap gap-2">
                                {documents.map((document) => {
                                    const selected = selectedEvaluationDocumentIds.includes(document.id);
                                    return (
                                        <Button
                                            key={document.id}
                                            type="button"
                                            variant={selected ? "default" : "outline"}
                                            size="sm"
                                            aria-pressed={selected}
                                            className="h-auto max-w-full whitespace-normal"
                                            onClick={() => toggleEvaluationDocument(document.id)}
                                        >
                                            <span className="min-w-0 break-words text-left">{document.title}</span>
                                        </Button>
                                    );
                                })}
                            </div>
                        ) : (
                            <p className="text-sm text-muted-foreground">No retrieval documents available.</p>
                        )}
                    </fieldset>
                    <FormGrid columns="2">
                        <FormField
                            label="Expected output text"
                            value={datasetCaseForm.expected_output_text}
                            onChange={(event) =>
                                setDatasetCaseForm((current) => ({
                                    ...current,
                                    expected_output_text: event.currentTarget.value,
                                }))
                            }
                            as="textarea"
                            rows={3}
                        />
                        <FormField
                            label="Expected output JSON"
                            value={datasetCaseForm.expected_output_json}
                            onChange={(event) =>
                                setDatasetCaseForm((current) => ({
                                    ...current,
                                    expected_output_json: event.currentTarget.value,
                                }))
                            }
                            as="textarea"
                            rows={3}
                            spellCheck={false}
                            className="font-mono text-sm/5"
                        />
                    </FormGrid>
                    <FormField
                        label="Notes"
                        value={datasetCaseForm.notes}
                        onChange={(event) =>
                            setDatasetCaseForm((current) => ({
                                ...current,
                                notes: event.currentTarget.value,
                            }))
                        }
                    />
                    <ActionBar align="start">
                        <Button
                            variant="outline"
                            disabled={createDatasetCaseMutation.isPending || !selectedDatasetId}
                            onClick={handleCreateCase}
                            type="button"
                        >
                            {createDatasetCaseMutation.isPending ? "Saving..." : "Add dataset case"}
                        </Button>
                    </ActionBar>
                </Stack>
            </AdvancedSettings>
        </section>
    );
}
