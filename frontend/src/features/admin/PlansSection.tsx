import { Button } from "@/components/ui/button";
import { FormField } from "@/components/ui/form-field";
import { Badge } from "@/components/ui/badge";
import { FormGrid } from "../../components/ui/FormGrid";
import { Switch } from "@/components/ui/switch";
import type { SubscriptionPlan } from "@/features/billing/api";
import { ActionBar, Stack } from "../../components/PageLayout";
import { SectionCard } from "../../components/Section";
import type { PlatformAdminModel } from "./usePlatformAdminContent";

export function PlansSection({ plans, model }: { plans: SubscriptionPlan[]; model: PlatformAdminModel }) {
    const create = model.newPlan;
    return (
        <SectionCard title="Subscription plans" description="Create new commercial tiers and tune existing plans.">
            <Stack gap="md">
                <div className="flex min-w-0 flex-col gap-3 rounded-md border border-border bg-card p-4 text-sm text-card-foreground">
                    <h3 className="text-sm/5 font-medium">Create plan</h3>
                    <FormGrid columns="2">
                        <FormField
                            label="Code"
                            value={create.code}
                            onChange={(e: any) => model.setNewPlan((v) => ({ ...v, code: e.target.value }))}
                        />
                        <FormField
                            label="Name"
                            value={create.name}
                            onChange={(e: any) => model.setNewPlan((v) => ({ ...v, name: e.target.value }))}
                        />
                        <FormField
                            label="Price (cents)"
                            value={create.price_cents}
                            onChange={(e: any) => model.setNewPlan((v) => ({ ...v, price_cents: e.target.value }))}
                        />
                        <FormField
                            label="Interval"
                            value={create.interval}
                            onChange={(e: any) => model.setNewPlan((v) => ({ ...v, interval: e.target.value }))}
                        />
                        <FormField
                            label="Features"
                            value={create.features}
                            onChange={(e: any) => model.setNewPlan((v) => ({ ...v, features: e.target.value }))}
                            description="Comma-separated feature labels"
                        />
                    </FormGrid>
                    <FormField
                        label="Description"
                        value={create.description}
                        onChange={(e: any) => model.setNewPlan((v) => ({ ...v, description: e.target.value }))}
                    />
                    <label className="flex items-center gap-2 text-sm/5">
                        <Switch
                            aria-label="Make new plan the default"
                            checked={create.is_default}
                            onCheckedChange={(checked) => model.setNewPlan((v) => ({ ...v, is_default: checked }))}
                        />
                        Make this plan the default
                    </label>
                    <ActionBar align="start">
                        <Button
                            variant="default"
                            disabled={model.createPlanMutation.isPending || create.code.trim().length < 2}
                            onClick={() =>
                                model.createPlanMutation.mutate({
                                    code: create.code.trim(),
                                    name: create.name.trim(),
                                    description: create.description.trim() || undefined,
                                    price_cents: Number(create.price_cents),
                                    interval: create.interval.trim(),
                                    is_default: create.is_default,
                                    features: create.features
                                        .split(",")
                                        .map((v) => v.trim())
                                        .filter(Boolean),
                                })
                            }
                            type="button"
                        >
                            {model.createPlanMutation.isPending ? "Creating..." : "Create plan"}
                        </Button>
                    </ActionBar>
                </div>

                <div className="flex flex-col gap-2">
                    {plans.map((plan) => {
                        const d = model.planDrafts[plan.id];
                        const saving =
                            model.updatePlanMutation.isPending && model.updatePlanMutation.variables?.id === plan.id;
                        return (
                            <div
                                key={plan.id}
                                className="flex min-w-0 flex-col gap-3 rounded-md border border-border bg-card p-4 text-sm text-card-foreground"
                            >
                                <div className="flex min-w-0 flex-wrap items-center gap-2">
                                    <p className="break-all font-medium">{plan.code}</p>
                                    {plan.is_default && <Badge variant="secondary">Default</Badge>}
                                </div>
                                <FormGrid columns="2">
                                    <FormField
                                        label="Name"
                                        value={d.name}
                                        onChange={(e: any) =>
                                            model.setPlanDrafts((v) => ({
                                                ...v,
                                                [plan.id]: { ...d, name: e.target.value },
                                            }))
                                        }
                                    />
                                    <FormField
                                        label="Price (cents)"
                                        value={d.price_cents}
                                        onChange={(e: any) =>
                                            model.setPlanDrafts((v) => ({
                                                ...v,
                                                [plan.id]: { ...d, price_cents: e.target.value },
                                            }))
                                        }
                                    />
                                    <FormField
                                        label="Interval"
                                        value={d.interval}
                                        onChange={(e: any) =>
                                            model.setPlanDrafts((v) => ({
                                                ...v,
                                                [plan.id]: { ...d, interval: e.target.value },
                                            }))
                                        }
                                    />
                                    <FormField
                                        label="Features"
                                        value={d.features}
                                        onChange={(e: any) =>
                                            model.setPlanDrafts((v) => ({
                                                ...v,
                                                [plan.id]: { ...d, features: e.target.value },
                                            }))
                                        }
                                    />
                                </FormGrid>
                                <FormField
                                    label="Description"
                                    value={d.description}
                                    onChange={(e: any) =>
                                        model.setPlanDrafts((v) => ({
                                            ...v,
                                            [plan.id]: { ...d, description: e.target.value },
                                        }))
                                    }
                                />
                                <div className="flex flex-wrap items-center gap-4">
                                    <label className="flex items-center gap-2 text-sm/5">
                                        <Switch
                                            aria-label={`Activate plan ${plan.code}`}
                                            checked={d.is_active}
                                            onCheckedChange={(checked) =>
                                                model.setPlanDrafts((v) => ({
                                                    ...v,
                                                    [plan.id]: { ...d, is_active: checked },
                                                }))
                                            }
                                        />
                                        Active
                                    </label>
                                    <label className="flex items-center gap-2 text-sm/5">
                                        <Switch
                                            aria-label={`Make plan ${plan.code} the default`}
                                            checked={d.is_default}
                                            onCheckedChange={(checked) =>
                                                model.setPlanDrafts((v) => ({
                                                    ...v,
                                                    [plan.id]: { ...d, is_default: checked },
                                                }))
                                            }
                                        />
                                        Default
                                    </label>
                                </div>
                                <ActionBar align="start">
                                    <Button
                                        variant="outline"
                                        disabled={saving}
                                        onClick={() => model.updatePlanMutation.mutate({ id: plan.id, draft: d })}
                                        type="button"
                                    >
                                        {saving ? "Saving..." : "Save plan"}
                                    </Button>
                                </ActionBar>
                            </div>
                        );
                    })}
                </div>
            </Stack>
        </SectionCard>
    );
}
