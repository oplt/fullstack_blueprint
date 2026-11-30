import { Button } from "@/components/ui/button";
import { FormField } from "@/components/ui/form-field";
import { FormGrid } from "../../components/ui/FormGrid";
import { Switch } from "@/components/ui/switch";
import { AdvancedSettings } from "../../components/ui/AdvancedSettings";
import type { EmailTemplate } from "@/features/notifications/emailTemplatesApi";
import { ActionBar, Stack } from "../../components/PageLayout";
import { SectionCard } from "../../components/Section";
import type { PlatformAdminModel } from "./usePlatformAdminContent";

export function TemplatesSection({ templates, model }: { templates: EmailTemplate[]; model: PlatformAdminModel }) {
    const n = model.newTemplate;
    return (
        <SectionCard title="Email templates" description="Create and update reusable transactional email templates.">
            <Stack gap="md">
                <AdvancedSettings title="Create email template">
                    <Stack gap="sm" className="pt-2">
                        <FormGrid columns="2">
                            <FormField
                                label="Key"
                                value={n.key}
                                onChange={(e: any) => model.setNewTemplate((v) => ({ ...v, key: e.target.value }))}
                            />
                            <FormField
                                label="Name"
                                value={n.name}
                                onChange={(e: any) => model.setNewTemplate((v) => ({ ...v, name: e.target.value }))}
                            />
                        </FormGrid>
                        <FormField
                            label="Subject"
                            value={n.subject_template}
                            onChange={(e: any) =>
                                model.setNewTemplate((v) => ({ ...v, subject_template: e.target.value }))
                            }
                        />
                        <FormField
                            label="HTML body"
                            value={n.html_template}
                            onChange={(e: any) =>
                                model.setNewTemplate((v) => ({ ...v, html_template: e.target.value }))
                            }
                            as="textarea"
                            rows={4}
                        />
                        <FormField
                            label="Text body"
                            value={n.text_template}
                            onChange={(e: any) =>
                                model.setNewTemplate((v) => ({ ...v, text_template: e.target.value }))
                            }
                            as="textarea"
                            rows={3}
                        />
                        <label className="flex items-center gap-2 text-sm/5">
                            <Switch
                                aria-label="Activate new template"
                                checked={n.is_active}
                                onCheckedChange={(checked) =>
                                    model.setNewTemplate((v) => ({ ...v, is_active: checked }))
                                }
                            />
                            Active
                        </label>
                        <ActionBar align="start">
                            <Button
                                variant="default"
                                disabled={model.createTemplateMutation.isPending || n.key.trim().length < 2}
                                onClick={() =>
                                    model.createTemplateMutation.mutate({
                                        key: n.key.trim(),
                                        name: n.name.trim(),
                                        subject_template: n.subject_template,
                                        html_template: n.html_template,
                                        text_template: n.text_template || null,
                                        is_active: n.is_active,
                                    })
                                }
                                type="button"
                            >
                                {model.createTemplateMutation.isPending ? "Creating..." : "Create template"}
                            </Button>
                        </ActionBar>
                    </Stack>
                </AdvancedSettings>

                <div className="flex flex-col gap-2">
                    {templates.map((item) => {
                        const d = model.templateDrafts[item.id];
                        const saving =
                            model.updateTemplateMutation.isPending &&
                            model.updateTemplateMutation.variables?.id === item.id;
                        return (
                            <div
                                key={item.id}
                                className="flex min-w-0 flex-col gap-3 rounded-md border border-border bg-card p-4 text-sm text-card-foreground"
                            >
                                <div className="flex min-w-0 flex-wrap items-center justify-between gap-2">
                                    <p className="break-all font-medium">{item.key}</p>
                                    <label className="flex items-center gap-2 text-sm/5">
                                        <Switch
                                            aria-label={`Activate template ${item.key}`}
                                            checked={d.is_active}
                                            onCheckedChange={(checked) =>
                                                model.setTemplateDrafts((v) => ({
                                                    ...v,
                                                    [item.id]: { ...d, is_active: checked },
                                                }))
                                            }
                                        />
                                        Active
                                    </label>
                                </div>
                                <AdvancedSettings title="Edit template">
                                    <Stack gap="sm" className="pt-2">
                                        <FormGrid columns="2">
                                            <FormField
                                                label="Name"
                                                value={d.name}
                                                onChange={(e: any) =>
                                                    model.setTemplateDrafts((v) => ({
                                                        ...v,
                                                        [item.id]: { ...d, name: e.target.value },
                                                    }))
                                                }
                                            />
                                            <FormField
                                                label="Subject"
                                                value={d.subject_template}
                                                onChange={(e: any) =>
                                                    model.setTemplateDrafts((v) => ({
                                                        ...v,
                                                        [item.id]: { ...d, subject_template: e.target.value },
                                                    }))
                                                }
                                            />
                                        </FormGrid>
                                        <FormField
                                            label="HTML body"
                                            value={d.html_template}
                                            onChange={(e: any) =>
                                                model.setTemplateDrafts((v) => ({
                                                    ...v,
                                                    [item.id]: { ...d, html_template: e.target.value },
                                                }))
                                            }
                                            as="textarea"
                                            rows={4}
                                        />
                                        <FormField
                                            label="Text body"
                                            value={d.text_template}
                                            onChange={(e: any) =>
                                                model.setTemplateDrafts((v) => ({
                                                    ...v,
                                                    [item.id]: { ...d, text_template: e.target.value },
                                                }))
                                            }
                                            as="textarea"
                                            rows={3}
                                        />
                                        <ActionBar align="start">
                                            <Button
                                                variant="outline"
                                                disabled={saving}
                                                onClick={() =>
                                                    model.updateTemplateMutation.mutate({ id: item.id, draft: d })
                                                }
                                                type="button"
                                            >
                                                {saving ? "Saving..." : "Save template"}
                                            </Button>
                                        </ActionBar>
                                    </Stack>
                                </AdvancedSettings>
                            </div>
                        );
                    })}
                </div>
            </Stack>
        </SectionCard>
    );
}
