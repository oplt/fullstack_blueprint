import type { ReactNode } from "react";
import { cn } from "@/lib/utils";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import type { HealthStatus } from "./types";
const STATUS_VARIANTS: Record<HealthStatus, "success" | "warning" | "destructive" | "outline" | "information"> = {
    healthy: "success",
    degraded: "warning",
    down: "destructive",
    unknown: "outline",
    not_configured: "information",
};

const ICON_TONES: Record<HealthStatus, string> = {
    healthy: "ds-success-tone",
    degraded: "ds-warning-tone",
    down: "ds-danger-tone",
    unknown: "",
    not_configured: "ds-information-tone",
};
type HealthStatusCardProps = {
    title: string;
    status: HealthStatus;
    detail: string;
    metric?: string | null;
    lastCheckedAt?: string | null;
    icon: ReactNode;
};
function formatCheckedAt(value?: string | null) {
    if (!value || !Number.isFinite(Date.parse(value))) return null;
    return new Intl.DateTimeFormat(undefined, { hour: "2-digit", minute: "2-digit", second: "2-digit" }).format(
        new Date(value),
    );
}
export function HealthStatusCard({ title, status, detail, metric, lastCheckedAt, icon }: HealthStatusCardProps) {
    const checkedAt = formatCheckedAt(lastCheckedAt);
    return (
        <Card as="article" size="sm" className="min-h-0">
            <CardHeader className="flex items-start justify-between gap-ui-xs">
                <div className="min-w-0">
                    <CardTitle as="h3">{title}</CardTitle>
                    <Badge className="mt-ui-xs" variant={STATUS_VARIANTS[status]}>
                        {status.replaceAll("_", " ")}
                    </Badge>
                </div>
                <div
                    className={cn(
                        "grid size-ui-xxl shrink-0 place-items-center rounded-md bg-muted text-muted-foreground",
                        ICON_TONES[status],
                    )}
                >
                    {icon}
                </div>
            </CardHeader>
            <CardContent className="flex flex-1 flex-col gap-ui-xs">
                {metric && <p className="ui-metric-value">{metric}</p>}
                <p className="flex-1 text-body-sm text-muted-foreground">{detail}</p>
                {checkedAt && <span className="ds-muted-caption">Checked {checkedAt}</span>}
            </CardContent>
        </Card>
    );
}
