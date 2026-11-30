import { Button } from "@/components/ui/button";
import { FormField } from "@/components/ui/form-field";
import { Switch } from "@/components/ui/switch";
import type { PlatformConfig } from "@/features/platform/api";
import { FormGrid } from "../../components/ui/FormGrid";
import { Stack } from "../../components/PageLayout";
import { ResponsiveCardGrid } from "../../components/Section";
import { SectionCard } from "../../components/Section";
import { getQueryErrorMessage } from "../../lib/queryErrors";
import type { PlatformAdminModel } from "./usePlatformAdminContent";

export function CloneConfigSection({ source, model }: { source: PlatformConfig; model: PlatformAdminModel }) {
    const draft = model.configDraft;
    const set = model.setConfigDraft;
    const activePack = source.available_module_packs.find((pack) => pack.key === draft.module_pack);
    return (
        <SectionCard
            title="Clone configuration"
            description="Set the product name, core domain terminology, module pack, and module visibility defaults."
            action={
                <Button
                    variant="default"
                    disabled={model.saveConfigMutation.isPending}
                    onClick={() =>
                        model.saveConfigMutation.mutate({
                            app_name: draft.app_name,
                            core_domain_singular: draft.core_domain_singular,
                            core_domain_plural: draft.core_domain_plural,
                            module_pack: draft.module_pack,
                            module_overrides: draft.module_states,
                            mfa_enabled: draft.mfa_enabled,
                        })
                    }
                    type="button"
                >
                    {model.saveConfigMutation.isPending ? "Saving..." : "Save platform config"}
                </Button>
            }
        >
            <Stack gap="md">
                {model.saveConfigMutation.isError && (
                    <div role="alert" className="rounded-lg border border-border p-3 text-sm/5">
                        {getQueryErrorMessage(model.saveConfigMutation.error, "Failed to save platform config.")}
                    </div>
                )}
                <FormGrid columns="2">
                    <FormField
                        label="App name"
                        value={draft.app_name}
                        onChange={(e: any) => set((v) => ({ ...v, app_name: e.target.value }))}
                    />
                    <FormField
                        label="Module pack"
                        as="select"
                        value={draft.module_pack}
                        onChange={(e: any) => {
                            const module_pack = e.target.value;
                            const defaults =
                                source.available_module_packs.find((pack) => pack.key === module_pack)?.modules ?? [];
                            set((v) => ({
                                ...v,
                                module_pack,
                                module_states: Object.fromEntries(
                                    source.module_catalog.map((item) => [item.key, defaults.includes(item.key)]),
                                ),
                            }));
                        }}
                    >
                        {source.available_module_packs.map((pack) => (
                            <option key={pack.key} value={pack.key}>
                                {pack.label}
                            </option>
                        ))}
                    </FormField>
                    <FormField
                        label="Core domain singular"
                        value={draft.core_domain_singular}
                        onChange={(e: any) => set((v) => ({ ...v, core_domain_singular: e.target.value }))}
                    />
                    <FormField
                        label="Core domain plural"
                        value={draft.core_domain_plural}
                        onChange={(e: any) => set((v) => ({ ...v, core_domain_plural: e.target.value }))}
                    />
                </FormGrid>
                {activePack && (
                    <div role="alert" className="rounded-lg border border-border p-3 text-sm/5">
                        {activePack.description}
                    </div>
                )}
                <div className="flex min-w-0 flex-col gap-2 rounded-md border border-border bg-card p-4 text-sm text-card-foreground">
                    <div className="flex min-w-0 flex-wrap items-start justify-between gap-3">
                        <div className="min-w-0">
                            <p>MFA authentication</p>
                            <p className="text-muted-foreground">
                                Show the authenticator code field on the login page.
                            </p>
                        </div>
                        <Switch
                            aria-label="Enable multi-factor authentication"
                            checked={draft.mfa_enabled}
                            onCheckedChange={(checked) => set((v) => ({ ...v, mfa_enabled: checked }))}
                        />
                    </div>
                </div>
                <div>
                    <p className="mb-2.5">Module access</p>
                    <ResponsiveCardGrid columns={2}>
                        {source.module_catalog.map((item) => (
                            <div
                                key={item.key}
                                className="flex min-w-0 flex-col gap-2 rounded-md border border-border bg-card p-4 text-sm text-card-foreground"
                            >
                                <div className="flex min-w-0 flex-wrap items-start justify-between gap-3">
                                    <div className="min-w-0">
                                        <p className="break-words">{item.label}</p>
                                        <p className="break-words text-muted-foreground">{item.description}</p>
                                    </div>
                                    <Switch
                                        aria-label={`Enable ${item.label}`}
                                        checked={draft.module_states[item.key] ?? false}
                                        onCheckedChange={(checked) =>
                                            set((v) => ({
                                                ...v,
                                                module_states: { ...v.module_states, [item.key]: checked },
                                            }))
                                        }
                                    />
                                </div>
                            </div>
                        ))}
                    </ResponsiveCardGrid>
                </div>
            </Stack>
        </SectionCard>
    );
}
