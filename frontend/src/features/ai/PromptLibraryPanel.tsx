import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { FormField } from "@/components/ui/form-field";
import { FormGrid } from "@/components/ui/FormGrid";
import { Sparkles } from "lucide-react";
import { EmptyState } from "../../components/Feedback";
import { ActionBar, Stack } from "../../components/PageLayout";
import { SectionCard } from "../../components/Section";
import type { AiStudioModel } from "./useAiStudioView";

export function PromptLibraryPanel({ m }: { m: AiStudioModel }) {
    const {
        templateForm,
        setTemplateForm,
        createTemplateMutation,
        promptTemplates,
        setSelectedTemplateId,
        selectedTemplateId,
    } = m;
    return (
        <SectionCard
            title="Prompt library"
            description="Create reusable prompt templates, then attach versioned variants with rollout and pricing metadata."
        >
            <Stack gap="md">
                <Stack gap="sm">
                    <FormGrid columns="2">
                        <FormField
                            label="Template key"
                            value={templateForm.key}
                            onChange={(event) =>
                                setTemplateForm((current) => ({ ...current, key: event.currentTarget.value }))
                            }
                        />
                        <FormField
                            label="Name"
                            value={templateForm.name}
                            onChange={(event) =>
                                setTemplateForm((current) => ({ ...current, name: event.currentTarget.value }))
                            }
                        />
                    </FormGrid>
                    <FormField
                        label="Description"
                        value={templateForm.description}
                        onChange={(event) =>
                            setTemplateForm((current) => ({ ...current, description: event.currentTarget.value }))
                        }
                        as="textarea"
                        rows={2}
                    />
                    <ActionBar align="start">
                        <Button
                            variant="default"
                            onClick={() => createTemplateMutation.mutate(templateForm)}
                            disabled={
                                createTemplateMutation.isPending ||
                                !templateForm.key.trim() ||
                                !templateForm.name.trim()
                            }
                            type="button"
                        >
                            {createTemplateMutation.isPending ? "Creating..." : "Create prompt template"}
                        </Button>
                    </ActionBar>
                </Stack>

                <section className="flex min-w-0 flex-col gap-3 border-t border-border pt-4">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                        <h3 className="text-base/6 font-semibold">Templates</h3>
                        <Badge variant="secondary">{promptTemplates.length}</Badge>
                    </div>
                    {promptTemplates.length > 0 ? (
                        <div className="flex max-h-96 flex-col gap-2 overflow-y-auto pr-1">
                            {promptTemplates.map((template) => (
                                <div
                                    key={template.id}
                                    className="flex min-w-0 flex-col gap-2 rounded-md border border-border bg-card p-3"
                                >
                                    <div className="flex min-w-0 flex-wrap items-start justify-between gap-2">
                                        <div className="min-w-0">
                                            <p className="break-words text-sm/5 font-medium">{template.name}</p>
                                            <p className="break-words text-xs/4 text-muted-foreground">
                                                {template.key}
                                            </p>
                                        </div>
                                        <div className="flex flex-row flex-wrap gap-2">
                                            {template.is_active && <Badge variant="success">active</Badge>}
                                            {template.active_version_id && (
                                                <Badge variant="outline">version pinned</Badge>
                                            )}
                                        </div>
                                    </div>
                                    {template.description && (
                                        <p className="whitespace-pre-wrap break-words text-sm text-muted-foreground">
                                            {template.description}
                                        </p>
                                    )}
                                    <ActionBar align="start">
                                        <Button
                                            variant="outline"
                                            size="sm"
                                            onClick={() => setSelectedTemplateId(template.id)}
                                            type="button"
                                        >
                                            {selectedTemplateId === template.id ? "Selected" : "Manage versions"}
                                        </Button>
                                    </ActionBar>
                                </div>
                            ))}
                        </div>
                    ) : (
                        <EmptyState
                            icon={<Sparkles />}
                            title="No prompts yet"
                            description="Create your first prompt template to start building reusable AI behaviors."
                        />
                    )}
                </section>
            </Stack>
        </SectionCard>
    );
}
