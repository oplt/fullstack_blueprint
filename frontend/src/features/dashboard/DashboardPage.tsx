import { useQuery } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import { listProjects } from "@/features/projects/api";
import { capabilityAvailability, serverStateFromPlatformMetadata } from "../../lib/capabilities";
import { useApplicationConfiguration } from "../../app/configuration";
import { ROUTES } from "../../app/routes";
import { queryKeys } from "../../lib/queryKeys";
import { AccountHealthCard } from "./AccountHealthCard";
import { DashboardCalendarSlot } from "./DashboardCalendarSlot";
import { DashboardMetrics } from "./DashboardMetrics";
import { ProjectSnapshot } from "./ProjectSnapshot";
import { RecentActivityCard } from "./RecentActivityCard";
import { useAuth } from "../identity/useAuth";
import { useNotifications } from "../notifications/useNotifications";
import { usePlatformMetadata } from "../platform/hooks";
import { PageHeader, PageShell, Stack } from "../../components/PageLayout";
import { ResponsiveCardGrid } from "../../components/Section";
import type { Notification } from "../notifications/api";

function unreadCountOf(notifications: Notification[] | undefined): number {
    return notifications?.filter((item) => !item.is_read).length ?? 0;
}

export default function DashboardPage() {
    const navigate = useNavigate();
    const { currentUser } = useAuth();
    const { data: platformMetadata } = usePlatformMetadata();
    const configuration = useApplicationConfiguration();
    const serverState = serverStateFromPlatformMetadata(platformMetadata);
    const projectsEnabled = capabilityAvailability("projects", configuration, serverState).available;
    const notificationsEnabled = capabilityAvailability("notifications", configuration, serverState).available;
    const calendarEnabled = capabilityAvailability("calendar", configuration, serverState).available;

    const projectsQuery = useQuery({
        queryKey: queryKeys.projects.all,
        queryFn: ({ signal }) => listProjects({ signal }),
        enabled: projectsEnabled,
    });
    const projects = projectsQuery.data?.items ?? [];
    const notificationsQuery = useNotifications({ enabled: notificationsEnabled });
    const coreDomainPlural = platformMetadata?.core_domain_plural ?? "Projects";
    const coreDomainSingular = platformMetadata?.core_domain_singular ?? "Project";
    const unreadCount = unreadCountOf(notificationsQuery.data);

    return (
        <PageShell width="wide">
            <PageHeader title="Dashboard" description="A clear overview of your workspace activity and health." />
            <DashboardMetrics
                user={currentUser}
                coreDomainPlural={coreDomainPlural}
                projectsEnabled={projectsEnabled}
                projectCount={projectsQuery.data?.total}
                projectsLoading={projectsQuery.isLoading}
                notificationsEnabled={notificationsEnabled}
                unreadCount={unreadCount}
                notificationsLoading={notificationsQuery.isLoading}
            />
            <Stack>
                <ResponsiveCardGrid columns={2}>
                    <ProjectSnapshot
                        enabled={projectsEnabled}
                        projects={projects}
                        isLoading={projectsQuery.isLoading}
                        isError={projectsQuery.isError}
                        error={projectsQuery.error}
                        coreDomainPlural={coreDomainPlural}
                        coreDomainSingular={coreDomainSingular}
                        onRetry={() => void projectsQuery.refetch()}
                        onCreate={() => navigate(ROUTES.projects)}
                    />
                    <AccountHealthCard user={currentUser} />
                </ResponsiveCardGrid>
                <ResponsiveCardGrid columns={2}>
                    <DashboardCalendarSlot
                        enabled={calendarEnabled}
                        projects={projects}
                        projectsLoading={projectsEnabled && projectsQuery.isLoading}
                        projectsEnabled={projectsEnabled}
                        onOpenProjects={() => navigate(ROUTES.projects)}
                    />
                    <RecentActivityCard
                        enabled={notificationsEnabled}
                        notifications={notificationsQuery.data}
                        isLoading={notificationsQuery.isLoading}
                        isError={notificationsQuery.isError}
                        error={notificationsQuery.error}
                        onRetry={() => void notificationsQuery.refetch()}
                    />
                </ResponsiveCardGrid>
            </Stack>
        </PageShell>
    );
}
