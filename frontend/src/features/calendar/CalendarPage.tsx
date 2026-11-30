import { Button } from "@/components/ui/button";
import { useQuery } from "@tanstack/react-query";
import { ArrowRight } from "lucide-react";
import { useNavigate } from "react-router-dom";
import { ROUTES } from "../../app/routes";
import { listProjects } from "@/features/projects/api";
import { queryKeys } from "../../lib/queryKeys";
import { DashboardCalendar } from "../dashboard/DashboardCalendar";
import { PageHeader, PageShell, PageToolbar } from "../../components/PageLayout";
import { QueryBoundary } from "../../components/ui/QueryBoundary";
import { usePlatformMetadata } from "../platform/hooks";
import { useApplicationConfiguration } from "../../app/configuration";
import { capabilityAvailability, serverStateFromPlatformMetadata } from "../../lib/capabilities";

export default function CalendarPage() {
    const navigate = useNavigate();
    const { data: platformMetadata } = usePlatformMetadata();
    const configuration = useApplicationConfiguration();
    const projectsEnabled = capabilityAvailability(
        "projects",
        configuration,
        serverStateFromPlatformMetadata(platformMetadata),
    ).available;
    const {
        data: projectsPage,
        isLoading: projectsLoading,
        isError: projectsIsError,
        error: projectsError,
        refetch: refetchProjects,
    } = useQuery({
        queryKey: queryKeys.projects.all,
        queryFn: ({ signal }) => listProjects({ signal }),
        enabled: projectsEnabled,
    });
    const projects = projectsPage?.items ?? [];

    const coreDomainPlural = platformMetadata?.core_domain_plural ?? "Projects";

    return (
        <PageShell width="wide">
            <PageHeader title="Calendar" description="Plan and review work across your workspace." />
            <PageToolbar>
                {projectsEnabled && (
                    <Button variant="outline" onClick={() => navigate(ROUTES.projects)} type="button">
                        Open {coreDomainPlural}
                        <ArrowRight />
                    </Button>
                )}
            </PageToolbar>

            <QueryBoundary
                isLoading={projectsEnabled && projectsLoading}
                isError={projectsEnabled && projectsIsError}
                error={projectsError}
                errorFallback={`Failed to load ${coreDomainPlural.toLowerCase()}.`}
                onRetry={() => void refetchProjects()}
                loadingFallback={
                    <DashboardCalendar
                        projects={[]}
                        projectsLoading={projectsEnabled}
                        projectsEnabled={projectsEnabled}
                        onOpenProjects={projectsEnabled ? () => navigate(ROUTES.projects) : undefined}
                        allowedViews={["day", "week", "month", "twelve_month"]}
                        initialView="twelve_month"
                    />
                }
            >
                <DashboardCalendar
                    projects={projects}
                    projectsLoading={false}
                    projectsEnabled={projectsEnabled}
                    onOpenProjects={projectsEnabled ? () => navigate(ROUTES.projects) : undefined}
                    allowedViews={["day", "week", "month", "twelve_month"]}
                    initialView="twelve_month"
                />
            </QueryBoundary>
        </PageShell>
    );
}
