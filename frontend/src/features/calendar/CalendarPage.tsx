import { useQuery } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import { ROUTES } from "@/lib/routePaths";
import { listProjects } from "@/features/projects/api";
import { queryKeys } from "../../lib/queryKeys";
import { DashboardCalendar } from "./DashboardCalendar";
import { PageShell } from "../../components/PageLayout";

export default function CalendarPage() {
    const navigate = useNavigate();
    const projectsEnabled = true;
    const { data: projectsPage, isLoading: projectsLoading } = useQuery({
        queryKey: queryKeys.projects.all,
        queryFn: ({ signal }) => listProjects({ signal }),
        enabled: projectsEnabled,
    });
    const projects = projectsPage?.items ?? [];

    return (
        <PageShell width="wide">
            {/*<PageHeader title="Calendar" description="Plan and review work across your workspace." />*/}
            <DashboardCalendar
                projects={projects}
                projectsLoading={projectsLoading}
                projectsEnabled={projectsEnabled}
                onOpenProjects={projectsEnabled ? () => navigate(ROUTES.projects) : undefined}
                allowedViews={["day", "week", "month", "twelve_month"]}
                initialView="twelve_month"
            />
        </PageShell>
    );
}
