import { Button } from "@/components/ui/button";
import type { ConfigSettingsResponse } from "@/features/admin/settingsApi";
import { Stack } from "../../components/PageLayout";
import { SectionCard } from "../../components/Section";
import { getQueryErrorMessage } from "../../lib/queryErrors";
import type { AdminSettingsModel } from "./useAdminSettingsContent";
import { ConfigEntryEditor } from "./SettingEditors";

type Props = { configData: ConfigSettingsResponse; model: AdminSettingsModel };

export function ConfigSettingsSection({ configData, model }: Props) {
    return (
        <SectionCard
            title="Settings"
            description="Manage application policies, email preferences, and user-facing limits."
            action={
                <Button
                    variant="default"
                    disabled={model.configMutation.isPending || model.changedConfigCount === 0}
                    onClick={() =>
                        model.configMutation.mutate({
                            items: configData.items.map((item) => ({
                                key: item.key,
                                value: model.configDrafts[item.key] ?? "",
                            })),
                        })
                    }
                    type="button"
                >
                    {model.configMutation.isPending ? "Saving..." : "Save settings"}
                </Button>
            }
        >
            <Stack gap="md">
                <div role="alert" className="rounded-lg border border-border p-3 text-sm/5">
                    {configData.notice}
                </div>
                {model.configMutation.isSuccess && (
                    <div role="alert" className="rounded-lg border border-border p-3 text-sm/5">
                        Config saved. Restart the backend if a startup-bound value changed.
                    </div>
                )}
                {model.configMutation.isError && (
                    <div role="alert" className="rounded-lg border border-border p-3 text-sm/5">
                        {getQueryErrorMessage(model.configMutation.error, "Failed to save config.")}
                    </div>
                )}
                <p className="text-sm text-muted-foreground">
                    {model.changedConfigCount > 0
                        ? `${model.changedConfigCount} unsaved change${model.changedConfigCount === 1 ? "" : "s"}`
                        : "No unsaved changes"}
                </p>
                <div className="grid grid-cols-1 items-start gap-3">
                    {configData.items.map((item) => (
                        <ConfigEntryEditor
                            key={item.key}
                            item={item}
                            value={model.configDrafts[item.key] ?? item.value}
                            onChange={(value) =>
                                model.setConfigDrafts((current) => ({
                                    ...current,
                                    [item.key]: value,
                                }))
                            }
                        />
                    ))}
                </div>
            </Stack>
        </SectionCard>
    );
}
