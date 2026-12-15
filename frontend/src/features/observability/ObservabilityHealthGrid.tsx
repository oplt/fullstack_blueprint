import type { ReactNode } from "react";
import {
    Server,
    Bug,
    RotateCw,
    HardDrive,
    Network,
    ChartNoAxesCombined,
    Clock3,
    Gauge,
    Activity,
    Globe2,
    History,
} from "lucide-react";
import { EmptyState } from "../../components/Feedback";
import { SectionCard } from "../../components/Section";
import { Skeleton } from "../../components/ui/skeleton";
import { fallbackItem, metricFor, type HealthKey } from "./observabilityModel";
import { HealthStatusCard } from "./HealthStatusCard";
import type { ObservabilityViewModel } from "./useObservabilityView";
import { buildGrafanaUrl, buildTempoExploreUrl, openExternalUrl } from "./urlBuilders";
import type { ObservabilityToolLink } from "./types";

const HEALTH_CARDS: Array<{ key: HealthKey; title: string; icon: ReactNode }> = [
    { key: "api", title: "API Status", icon: <Server aria-hidden="true" className="size-4" /> },
    {
        key: "frontend",
        title: "Frontend Status",
        icon: <Globe2 aria-hidden="true" className="size-4" />,
    },
    { key: "database", title: "Database", icon: <HardDrive aria-hidden="true" className="size-4" /> },
    { key: "cache", title: "Cache / Redis", icon: <RotateCw aria-hidden="true" className="size-4" /> },
    { key: "workers", title: "Worker Queue", icon: <History aria-hidden="true" className="size-4" /> },
    {
        key: "backgroundJobs",
        title: "Background Jobs",
        icon: <Clock3 aria-hidden="true" className="size-4" />,
    },
    { key: "errorRate", title: "Error Rate", icon: <Bug aria-hidden="true" className="size-4" /> },
    {
        key: "requestLatency",
        title: "Request Latency",
        icon: <Gauge aria-hidden="true" className="size-4" />,
    },
    {
        key: "prometheus",
        title: "Prometheus",
        icon: <HardDrive aria-hidden="true" className="size-4" />,
    },
    {
        key: "grafana",
        title: "Grafana",
        icon: <ChartNoAxesCombined aria-hidden="true" className="size-4" />,
    },
    { key: "tempo", title: "Tempo", icon: <Activity aria-hidden="true" className="size-4" /> },
];

const HEALTH_GRID_CLASS =
    "grid w-full min-w-0 grid-cols-1 items-stretch gap-[var(--layout-gap,0.75rem)] @min-[640px]/page-content:grid-cols-2 @min-[720px]/page-content:grid-cols-3";

type Props = Pick<ObservabilityViewModel, "context" | "healthItems" | "linksQuery" | "statusQuery">;

type HealthAction = {
    label: string;
    link: ObservabilityToolLink;
    url: string | null;
};

function buildHealthActions(
    links: NonNullable<ObservabilityViewModel["linksQuery"]["data"]> | undefined,
    context: ObservabilityViewModel["context"],
): Partial<Record<HealthKey, HealthAction>> {
    if (!links) return {};
    const dashboard = (key: keyof typeof links.dashboards) => {
        const link = links.dashboards[key];
        const fallback = links.dashboards.application_overview;
        const target = link.configured && link.url ? link : fallback;
        return { link: target, url: buildGrafanaUrl(target.url, context) };
    };
    return {
        api: { label: "Open API view", ...dashboard("api") },
        frontend: {
            label: "Open frontend view",
            ...dashboard("frontend"),
        },
        database: { label: "Open database view", ...dashboard("database") },
        cache: { label: "Open cache view", ...dashboard("cache") },
        workers: { label: "Open workers", ...dashboard("workers") },
        backgroundJobs: {
            label: "Open workers",
            ...dashboard("workers"),
        },
        errorRate: { label: "Open errors", ...dashboard("errors") },
        requestLatency: { label: "Open latency view", ...dashboard("api") },
        prometheus: {
            label: "Open Prometheus",
            link: links.prometheus_url,
            url: buildGrafanaUrl(links.prometheus_url.url, context),
        },
        grafana: {
            label: "Open dashboard",
            ...dashboard("application_overview"),
        },
        tempo: {
            label: "Explore traces",
            link: links.tempo_explore_url,
            url: buildTempoExploreUrl(links.tempo_explore_url.url, context),
        },
    };
}

export function ObservabilityHealthGrid({ context, healthItems, linksQuery, statusQuery }: Props) {
    const actions = buildHealthActions(linksQuery.data, context);
    return (
        <SectionCard
            title="System health"
            description="Lightweight checks from the app plus local observability tool reachability."
        >
            {statusQuery.isLoading ? (
                <div className={HEALTH_GRID_CLASS} data-columns="3">
                    {Array.from({ length: 8 }).map((_, index) => (
                        <Skeleton key={index} className="h-24 w-full" />
                    ))}
                </div>
            ) : statusQuery.isError ? (
                <EmptyState
                    icon={<Network />}
                    title="Health checks are unavailable"
                    description="The page could not load observability status right now. Tool links remain available when configured."
                />
            ) : (
                <div className={HEALTH_GRID_CLASS} data-columns="3">
                    {HEALTH_CARDS.map((card) => {
                        const item = healthItems[card.key] ?? fallbackItem("Status check is not configured");
                        const action = actions[card.key];
                        return (
                            <HealthStatusCard
                                key={card.key}
                                title={card.title}
                                status={item.status}
                                detail={item.detail}
                                metric={metricFor(item)}
                                lastCheckedAt={item.last_checked_at}
                                icon={card.icon}
                                action={
                                    action
                                        ? {
                                              label: action.label,
                                              url: action.url,
                                              allowed: action.link.allowed,
                                              configured: action.link.configured,
                                              onOpen: openExternalUrl,
                                          }
                                        : undefined
                                }
                            />
                        );
                    })}
                    {linksQuery.data && (
                        <HealthStatusCard
                            title="Scheduled Tasks"
                            detail="Cron jobs, periodic jobs, execution duration, failed runs, and missed schedules."
                            icon={<Clock3 color="primary" />}
                            action={{
                                label: "Open schedules",
                                url: buildGrafanaUrl(
                                    (linksQuery.data.dashboards.scheduled_tasks.configured
                                        ? linksQuery.data.dashboards.scheduled_tasks
                                        : linksQuery.data.dashboards.application_overview
                                    ).url,
                                    context,
                                ),
                                allowed: (linksQuery.data.dashboards.scheduled_tasks.configured
                                    ? linksQuery.data.dashboards.scheduled_tasks
                                    : linksQuery.data.dashboards.application_overview
                                ).allowed,
                                configured: true,
                                onOpen: openExternalUrl,
                            }}
                        />
                    )}
                </div>
            )}
        </SectionCard>
    );
}
