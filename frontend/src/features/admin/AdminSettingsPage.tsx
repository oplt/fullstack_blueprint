import { useQuery } from "@tanstack/react-query";
import { getConfigSettings } from "@/features/admin/settingsApi";
import type { ConfigSettingsResponse } from "@/features/admin/settingsApi";
import { queryKeys } from "../../lib/queryKeys";
import { AdministrationTabs } from "../../app/AdministrationTabs";
import { PageHeader, PageShell, Stack } from "../../components/PageLayout";
import { QueryErrorAlert } from "../../components/ui/QueryBoundary";
import { getQueryErrorMessage } from "../../lib/queryErrors";
import { useAdminSettingsContent } from "./useAdminSettingsContent";
import { ConfigSettingsSection } from "./ConfigSettingsSection";

type AdminSettingsContentProps = {
    configData: ConfigSettingsResponse;
    configErrorMessage: string;
    hasConfigError: boolean;
};

function AdminSettingsContent(props: AdminSettingsContentProps) {
    const model = useAdminSettingsContent(props.configData);
    return (
        <PageShell width="wide">
            <AdministrationTabs />
            <PageHeader
                title="Configurations"
                description="Manage application policies, email preferences, and user-facing limits."
            />
            {props.hasConfigError && (
                <div role="alert" className="rounded-lg border border-border p-3 text-sm/5">
                    {props.configErrorMessage}
                </div>
            )}
            <ConfigSettingsSection configData={props.configData} model={model} />
        </PageShell>
    );
}

function AdminSettingsLoading() {
    return (
        <PageShell width="wide">
            <div className="flex flex-col gap-4">
                <div className="h-24 animate-pulse rounded-md bg-muted" />
                <div className="h-24 animate-pulse rounded-md bg-muted" />
            </div>
        </PageShell>
    );
}

export default function AdminSettingsPage() {
    const config = useQuery({
        queryKey: queryKeys.settings.config,
        queryFn: ({ signal }) => getConfigSettings({ signal }),
    });
    if (config.isLoading && !config.data) return <AdminSettingsLoading />;
    if (!config.data)
        return (
            <PageShell width="wide">
                <AdministrationTabs />
                <Stack gap="sm">
                    <QueryErrorAlert
                        error={config.error ?? new Error("Failed to load config values.")}
                        fallback="Failed to load config values."
                        title="Config"
                        onRetry={() => void config.refetch()}
                    />
                </Stack>
            </PageShell>
        );
    return (
        <AdminSettingsContent
            configData={config.data}
            configErrorMessage={getQueryErrorMessage(config.error, "Failed to load config values.")}
            hasConfigError={config.isError}
        />
    );
}
