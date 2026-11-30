import { useTranslation } from "react-i18next";
import { useSearchParams } from "react-router-dom";
import { SettingsTabs } from "../../app/SettingsTabs";
import { PageShell } from "../../components/PageLayout";
import { QueryErrorAlert } from "../../components/ui/QueryBoundary";
import { Skeleton } from "../../components/ui/skeleton";
import { Tabs, TabsList, TabsPanel, TabsTrigger } from "../../components/ui/tabs";
import { usePlatformMetadata } from "../platform/hooks";
import { MessagingSettings } from "../messaging";
import { NotificationsContent } from "../notifications/NotificationsPage";
import {
    AccountSection,
    MfaSection,
    PasswordSection,
    ProfileSummary,
    PublicProfileSection,
    SessionsSection,
} from "./ProfileSections";
import { useProfileView } from "./useProfileView";

// eslint-disable-next-line complexity
export default function ProfilePage() {
    const m = useProfileView();
    const { t } = useTranslation();
    const [searchParams] = useSearchParams();
    const { data: metadata } = usePlatformMetadata();
    const messagingEnabled = metadata?.available_features?.includes("messaging") ?? false;
    const notificationsEnabled = metadata?.available_features?.includes("notifications") ?? false;
    const requestedTab = searchParams.get("tab");
    const defaultTab =
        requestedTab === "messaging" || (requestedTab === "notifications" && notificationsEnabled)
            ? requestedTab
            : "account";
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
                <div className="flex gap-ui-md">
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
                </div>
            </PageShell>
        );
    const userId = m.userQuery.data?.id;
    return (
        <PageShell width="wide">
            <SettingsTabs />
            <Tabs defaultValue={defaultTab}>
                <TabsList aria-label={t("profile.sections", { defaultValue: "Profile settings sections" })}>
                    <TabsTrigger value="account">{t("profile.account", { defaultValue: "Profile" })}</TabsTrigger>
                    <TabsTrigger value="messaging">{t("profile.messaging", { defaultValue: "Messaging" })}</TabsTrigger>
                    {notificationsEnabled && (
                        <TabsTrigger value="notifications">
                            {t("profile.notifications", { defaultValue: "Notifications" })}
                        </TabsTrigger>
                    )}
                </TabsList>
                <TabsPanel value="account" className="grid gap-ui-sm">
                    <div className="grid grid-cols-1 items-start gap-ui-md">
                        <ProfileSummary m={m} />
                        <AccountSection m={m} />
                        <MfaSection m={m} />
                    </div>
                    <div className="grid grid-cols-1 gap-ui-md">
                        <PublicProfileSection m={m} />
                        <div className="flex gap-ui-md">
                            <SessionsSection m={m} />
                            <PasswordSection m={m} />
                        </div>
                    </div>
                </TabsPanel>
                <TabsPanel value="messaging" className="grid gap-ui-md">
                    {messagingEnabled && userId ? (
                        <MessagingSettings userId={userId} />
                    ) : (
                        <p className="ds-muted-copy" role="status">
                            {t("profile.messagingDisabled", {
                                defaultValue: "Messaging is not enabled in this deployment.",
                            })}
                        </p>
                    )}
                </TabsPanel>
                {notificationsEnabled && (
                    <TabsPanel value="notifications" className="grid gap-ui-md">
                        <NotificationsContent />
                    </TabsPanel>
                )}
            </Tabs>
        </PageShell>
    );
}
