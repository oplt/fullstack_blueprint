import type { NotificationPreferences } from "@/features/notifications/api";
import { QueryBoundary } from "../../components/ui/QueryBoundary";
import { SectionCard } from "../../components/Section";
import { Switch } from "../../components/ui/switch";
import type { useNotificationPreferences } from "./useNotificationPreferences";
import type { useNotificationMutations } from "./useNotificationMutations";

type Props = {
    query: ReturnType<typeof useNotificationPreferences>;
    mutation: ReturnType<typeof useNotificationMutations>["preferences"];
};

const preferenceOptions: Array<{
    key: keyof NotificationPreferences;
    id: string;
    label: string;
    description: string;
}> = [
    {
        key: "email_enabled",
        id: "email-notifications",
        label: "Email notifications",
        description: "Receive operational updates and account messages in your inbox.",
    },
    {
        key: "push_enabled",
        id: "push-notifications",
        label: "Push notifications",
        description: "Surface urgent activity directly inside the app experience.",
    },
    {
        key: "marketing_enabled",
        id: "marketing-emails",
        label: "Marketing emails",
        description: "Get launch announcements, feature roundups, and educational updates.",
    },
];

export function NotificationPreferencesForm({ query, mutation }: Props) {
    return (
        <SectionCard title="Delivery preferences" description="Choose how you want this workspace to reach you.">
            <QueryBoundary
                isLoading={query.isLoading}
                isError={query.isError}
                error={query.error}
                errorFallback="Failed to load notification preferences."
                onRetry={() => void query.refetch()}
            >
                <div className="grid gap-3">
                    {preferenceOptions.map((option) => (
                        <label
                            key={option.key}
                            htmlFor={option.id}
                            className="flex items-start gap-3 rounded-xl border border-border bg-card p-4"
                        >
                            <Switch
                                id={option.id}
                                checked={query.data?.[option.key] ?? false}
                                disabled={mutation.isPending}
                                aria-describedby={`${option.id}-description`}
                                onCheckedChange={(checked) => mutation.mutate({ [option.key]: checked })}
                            />
                            <span className="grid min-w-0 gap-1">
                                <span className="break-words font-medium">{option.label}</span>
                                <span
                                    id={`${option.id}-description`}
                                    className="break-words text-sm/5 text-muted-foreground"
                                >
                                    {option.description}
                                </span>
                            </span>
                        </label>
                    ))}
                </div>
            </QueryBoundary>
        </SectionCard>
    );
}
