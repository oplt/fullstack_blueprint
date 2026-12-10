import { useQuery } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import { ROUTES } from "../../app/routes";
import { listProjects } from "@/features/projects/api";
import { queryKeys } from "../../lib/queryKeys";
import { DashboardCalendar } from "../dashboard/DashboardCalendar";
import { PageShell } from "../../components/PageLayout";
import { QueryBoundary } from "../../components/ui/QueryBoundary";
import { useCapabilityAvailability } from "../capabilities/hooks";
import { useApplicationConfiguration } from "../../app/configuration";
import { capabilityAvailability, serverStateFromCapabilityAvailability } from "../../lib/capabilities";

export default function CalendarPage() {
    const navigate = useNavigate();
    const { data: serverAvailability } = useCapabilityAvailability();
    const configuration = useApplicationConfiguration();
    const projectsEnabled = capabilityAvailability(
        "projects",
        configuration,
        serverStateFromCapabilityAvailability(serverAvailability),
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

    const coreDomainPlural = "Projects";

    return (
        <PageShell width="wide">
            {/*<PageHeader title="Calendar" description="Plan and review work across your workspace." />*/}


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
