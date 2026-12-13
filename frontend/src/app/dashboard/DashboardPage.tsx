import { useQuery } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import { listProjects } from "@/features/projects/api";
import { ROUTES } from "@/lib/routePaths";
import { queryKeys } from "../../lib/queryKeys";
import { DashboardCalendarSlot } from "./DashboardCalendarSlot";
import { DashboardMetrics } from "@/features/dashboard/DashboardMetrics";
import { ProjectSnapshot } from "@/features/dashboard/ProjectSnapshot";
import { useAuth } from "@/features/identity/useAuth";
import { useNotificationCounts } from "@/features/notifications/useNotifications";
import { PageHeader, PageShell, Stack } from "../../components/PageLayout";
import { ResponsiveCardGrid } from "../../components/Section";

export default function DashboardPage() {
    const navigate = useNavigate();
    const { currentUser } = useAuth();
    const projectsEnabled = true;
    const notificationsEnabled = true;
    const calendarEnabled = true;

    const projectsQuery = useQuery({
        queryKey: queryKeys.projects.all,
        queryFn: ({ signal }) => listProjects({ signal }),
        enabled: projectsEnabled,
    });
    const projects = projectsQuery.data?.items ?? [];
    const notificationsQuery = useNotificationCounts(notificationsEnabled);
    const coreDomainPlural = "Projects";
    const coreDomainSingular = "Project";
    const unreadCount = notificationsQuery.data?.unread ?? 0;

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
                    {/*<AccountHealthCard user={currentUser} />*/}
                    <DashboardCalendarSlot
                        enabled={calendarEnabled}
                        projects={projects}
                        projectsLoading={projectsEnabled && projectsQuery.isLoading}
                        projectsEnabled={projectsEnabled}
                        onOpenProjects={() => navigate(ROUTES.projects)}
                    />
                </ResponsiveCardGrid>
            </Stack>
        </PageShell>
    );
}
