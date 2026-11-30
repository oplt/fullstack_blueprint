import { Button } from "@/components/ui/button";
import { FormField } from "@/components/ui/form-field";
import { FormGrid } from "../../components/ui/FormGrid";
import { HardDrive } from "lucide-react";
import type { DatabaseSetting } from "@/features/admin/settingsApi";
import { EmptyState } from "../../components/Feedback";
import { ActionBar, Stack } from "../../components/PageLayout";
import { SectionCard } from "../../components/Section";
import { getQueryErrorMessage } from "../../lib/queryErrors";
import type { AdminSettingsModel } from "./useAdminSettingsContent";
import { DatabaseSettingEditor } from "./SettingEditors";

export function DatabaseSettingsSections({
    settings,
    model,
}: {
    settings: DatabaseSetting[];
    model: AdminSettingsModel;
}) {
    const create = model.createDatabaseMutation;
    return (
        <div className="grid grid-cols-1 items-start gap-4">
            <SectionCard
                title="Add database setting"
                description="Store arbitrary key/value settings inside the database."
            >
                <Stack gap="sm">
                    {create.isSuccess && (
                        <div role="alert" className="rounded-lg border border-border p-3 text-sm/5">
                            Database setting created.
                        </div>
                    )}
                    {create.isError && (
                        <div role="alert" className="rounded-lg border border-border p-3 text-sm/5">
                            {getQueryErrorMessage(create.error, "Failed to create database setting.")}
                        </div>
                    )}
                    <FormGrid columns="2">
                        <FormField
                            label="Key"
                            value={model.newSetting.key}
                            onChange={(event: any) =>
                                model.setNewSetting((current) => ({ ...current, key: event.target.value }))
                            }
                        />
                    </FormGrid>
                    <FormField
                        label="Value"
                        value={model.newSetting.value}
                        onChange={(event: any) =>
                            model.setNewSetting((current) => ({ ...current, value: event.target.value }))
                        }
                        as="textarea"
                        rows={3}
                    />
                    <FormField
                        label="Description"
                        value={model.newSetting.description}
                        onChange={(event: any) =>
                            model.setNewSetting((current) => ({ ...current, description: event.target.value }))
                        }
                        as="textarea"
                        rows={3}
                    />
                    <ActionBar align="start">
                        <Button
                            variant="default"
                            disabled={create.isPending || !model.newSetting.key.trim()}
                            onClick={() =>
                                create.mutate({
                                    key: model.newSetting.key.trim(),
                                    value: model.newSetting.value,
                                    description: model.newSetting.description || undefined,
                                })
                            }
                            type="button"
                        >
                            {create.isPending ? "Adding..." : "Add setting"}
                        </Button>
                    </ActionBar>
                </Stack>
            </SectionCard>
            <SectionCard
                title="Database settings"
                description="Review, edit, and delete runtime settings stored in the database."
            >
                {settings.length > 0 ? (
                    <div className="grid grid-cols-1 items-start gap-3">
                        {settings.map((item) => {
                            const draft = model.databaseDrafts[item.id] ?? {
                                value: item.value,
                                description: item.description ?? "",
                            };
                            return (
                                <DatabaseSettingEditor
                                    key={item.id}
                                    item={item}
                                    draft={draft}
                                    onDraftChange={(next) =>
                                        model.setDatabaseDrafts((current) => ({ ...current, [item.id]: next }))
                                    }
                                    onSave={() => model.updateDatabaseMutation.mutate({ id: item.id, ...draft })}
                                    onDelete={() => model.deleteDatabaseMutation.mutate(item.id)}
                                    isSaving={
                                        model.updateDatabaseMutation.isPending &&
                                        model.updateDatabaseMutation.variables?.id === item.id
                                    }
                                    isDeleting={
                                        model.deleteDatabaseMutation.isPending &&
                                        model.deleteDatabaseMutation.variables === item.id
                                    }
                                />
                            );
                        })}
                    </div>
                ) : (
                    <EmptyState
                        icon={<HardDrive />}
                        title="No database settings yet"
                        description="Create a setting when you need runtime-configurable values stored in the database."
                    />
                )}
            </SectionCard>
        </div>
    );
}
