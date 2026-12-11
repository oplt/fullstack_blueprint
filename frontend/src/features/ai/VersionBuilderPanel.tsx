import { useId } from "react";
import { Button } from "@/components/ui/button";
import { FormField } from "@/components/ui/form-field";
import { FormGrid } from "@/components/ui/FormGrid";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { AdvancedSettings } from "../../components/ui/AdvancedSettings";
import { ActionBar, Stack } from "../../components/PageLayout";
import { SectionCard } from "../../components/Section";
import type { AiStudioModel } from "./useAiStudioView";
import { firstSchemaError, promptVersionDraftSchema } from "./studioUtils";
import { VersionList } from "./VersionList";

type VersionForm = AiStudioModel["versionForm"];

export function VersionBuilderPanel({ m }: { m: AiStudioModel }) {
    const {
        selectedTemplateId,
        setSelectedTemplateId,
        promptTemplates,
        versionForm,
        setVersionForm,
        providers,
        createVersionMutation,
        parseVariableDefinitions,
        notify,
    } = m;
    const publishId = useId();
    const pending = createVersionMutation.isPending;

    const updateVersion = (patch: Partial<VersionForm>) => {
        setVersionForm((current) => ({ ...current, ...patch }));
    };

    const handleCreateVersion = () => {
        if (pending) return;
        const result = promptVersionDraftSchema.safeParse(versionForm);
        if (!result.success) {
            notify({ message: firstSchemaError(result), severity: "error" });
            return;
        }
        createVersionMutation.mutate({
            templateId: selectedTemplateId,
            payload: {
                provider_key: result.data.provider_key,
                model_name: result.data.model_name,
                system_prompt: result.data.system_prompt,
                user_prompt_template: result.data.user_prompt_template,
                variable_definitions: parseVariableDefinitions(result.data.variable_names),
                response_format: result.data.response_format,
                temperature: Number(result.data.temperature),
                rollout_percentage: Number(result.data.rollout_percentage),
                is_published: result.data.is_published,
                input_cost_per_million: Number(result.data.input_cost_per_million),
                output_cost_per_million: Number(result.data.output_cost_per_million),
            },
        });
    };

    return (
        <SectionCard
            title="Version builder"
            description="Create deployable versions for the selected prompt template with model, prompt and rollout settings."
        >
            <Stack gap="md">
                <FormGrid columns="2">
                    <section className="flex min-w-0 flex-col gap-3">
                        <h3 className="text-base/6 font-semibold">Basic configuration</h3>
                        <FormGrid columns="2">
                            <FormField
                                as="select"
                                label="Selected template"
                                value={selectedTemplateId}
                                onChange={(event) => setSelectedTemplateId(event.currentTarget.value)}
                            >
                                <option value="" disabled>
                                    {promptTemplates.length ? "Select a template" : "No prompt templates available"}
                                </option>
                                {promptTemplates.map((template) => (
                                    <option key={template.id} value={template.id}>
                                        {template.name}
                                    </option>
                                ))}
                            </FormField>
                            <FormField
                                as="select"
                                label="Provider"
                                value={versionForm.provider_key}
                                onChange={(event) => updateVersion({ provider_key: event.currentTarget.value })}
                            >
                                {providers.map((provider) => (
                                    <option key={provider.key} value={provider.key}>
                                        {provider.label}
                                    </option>
                                ))}
                            </FormField>
                            <FormField
                                label="Model name"
                                value={versionForm.model_name}
                                onChange={(event) => updateVersion({ model_name: event.currentTarget.value })}
                            />
                            <FormField
                                as="select"
                                label="Response format"
                                value={versionForm.response_format}
                                onChange={(event) =>
                                    updateVersion({
                                        response_format: event.currentTarget.value as VersionForm["response_format"],
                                    })
                                }
                            >
                                <option value="text">Text</option>
                                <option value="json">JSON</option>
                            </FormField>
                        </FormGrid>
                    </section>

                    <section className="flex min-w-0 flex-col gap-3">
                        <h3 className="text-base/6 font-semibold">Prompt configuration</h3>
                        <Stack gap="sm">
                            <FormField
                                label="System prompt"
                                value={versionForm.system_prompt}
                                onChange={(event) => updateVersion({ system_prompt: event.currentTarget.value })}
                                as="textarea"
                                rows={4}
                            />
                            <FormField
                                label="User prompt template"
                                value={versionForm.user_prompt_template}
                                onChange={(event) => updateVersion({ user_prompt_template: event.currentTarget.value })}
                                as="textarea"
                                rows={6}
                            />
                            <FormField
                                label="Variable names"
                                description="Comma-separated variable names available to the prompt template."
                                value={versionForm.variable_names}
                                onChange={(event) => updateVersion({ variable_names: event.currentTarget.value })}
                            />
                        </Stack>
                    </section>
                </FormGrid>

                <AdvancedSettings title="Advanced configuration">
                    <Stack gap="sm" className="pt-2">
                        <FormGrid columns="2">
                            <FormField
                                type="number"
                                label="Temperature"
                                description="Between 0 and 2."
                                min={0}
                                max={2}
                                step={0.1}
                                value={versionForm.temperature}
                                onChange={(event) => updateVersion({ temperature: event.currentTarget.value })}
                            />
                            <FormField
                                type="number"
                                label="Rollout percentage"
                                description="Percentage of runs that may receive this version."
                                min={0}
                                max={100}
                                step={1}
                                value={versionForm.rollout_percentage}
                                onChange={(event) => updateVersion({ rollout_percentage: event.currentTarget.value })}
                            />
                            <FormField
                                type="number"
                                label="Input cost / million"
                                description="Provider cost per million input tokens."
                                min={0}
                                step={0.01}
                                value={versionForm.input_cost_per_million}
                                onChange={(event) =>
                                    updateVersion({ input_cost_per_million: event.currentTarget.value })
                                }
                            />
                            <FormField
                                type="number"
                                label="Output cost / million"
                                description="Provider cost per million output tokens."
                                min={0}
                                step={0.01}
                                value={versionForm.output_cost_per_million}
                                onChange={(event) =>
                                    updateVersion({ output_cost_per_million: event.currentTarget.value })
                                }
                            />
                        </FormGrid>
                        <div className="flex min-w-0 items-center justify-between gap-3">
                            <div className="min-w-0">
                                <Label htmlFor={publishId}>Publish immediately</Label>
                                <p className="text-sm text-muted-foreground">
                                    Make this version available to runs after creation.
                                </p>
                            </div>
                            <Switch
                                id={publishId}
                                checked={versionForm.is_published}
                                onCheckedChange={(checked) => updateVersion({ is_published: checked })}
                            />
                        </div>
                    </Stack>
                </AdvancedSettings>

                <ActionBar align="start">
                    <Button
                        variant="default"
                        disabled={
                            pending ||
                            !selectedTemplateId ||
                            !versionForm.model_name.trim() ||
                            !versionForm.user_prompt_template.trim()
                        }
                        onClick={handleCreateVersion}
                        type="button"
                    >
                        {pending ? "Saving..." : "Create prompt version"}
                    </Button>
                </ActionBar>

                {selectedTemplateId ? (
                    <VersionList model={m} />
                ) : (
                    <p role="status" className="text-sm text-muted-foreground">
                        Select a prompt template to inspect and manage its versions.
                    </p>
                )}
            </Stack>
        </SectionCard>
    );
}
