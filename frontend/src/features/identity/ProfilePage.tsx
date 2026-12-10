import { useSearchParams } from "react-router-dom";
import { SettingsTabs } from "../../app/SettingsTabs";
import { PageHeader, PageShell, Stack } from "../../components/PageLayout";
import { QueryErrorAlert } from "../../components/ui/QueryBoundary";
import { Skeleton } from "../../components/ui/skeleton";
import { useCapabilityAvailability } from "../capabilities/hooks";
import { NotificationsContent } from "../notifications/NotificationsPage";
import { ProfileSummary, SessionsSection } from "./ProfileSections";
import { useProfileView } from "./useProfileView";

// eslint-disable-next-line complexity
export default function ProfilePage() {
    const m = useProfileView();
    const [searchParams] = useSearchParams();
    const { data: metadata } = useCapabilityAvailability();
    const notificationsEnabled = metadata?.available_features?.includes("notifications") ?? false;
    const showNotifications = searchParams.get("tab") === "notifications" && notificationsEnabled;
    if (m.userQuery.isLoading || m.profileQuery.isLoading)
        return (
            <PageShell width="wide">
                <SettingsTabs />
                <Skeleton className="h-105" />
            </PageShell>
        );
    if (m.userQuery.isError || m.profileQuery.isError)
        return (
            <PageShell width="wide">
                <SettingsTabs />
                <Stack gap="sm">
                    {m.userQuery.isError && (
                        <QueryErrorAlert
                            error={m.userQuery.error}
                            fallback="Failed to load account details."
                            onRetry={() => void m.userQuery.refetch()}
                        />
                    )}
                    {m.profileQuery.isError && (
                        <QueryErrorAlert
                            error={m.profileQuery.error}
                            fallback="Failed to load profile details."
                            onRetry={() => void m.profileQuery.refetch()}
                        />
                    )}
                </Stack>
            </PageShell>
        );
    return (
        <PageShell width="wide">
            <SettingsTabs />
            <PageHeader
                title={showNotifications ? "Notifications" : "Profile"}
                description={
                    showNotifications
                        ? "Review workspace activity and manage notification preferences."
                        : "Manage your account and security details."
                }
            />
            {showNotifications ? (
                <NotificationsContent />
            ) : (
                <div className="flex flex-col gap-4">
                    <ProfileSummary m={m} />
                    <SessionsSection m={m} />
                </div>
            )}
        </PageShell>
    );
}
