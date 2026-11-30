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
    healthy: "status-success",
    degraded: "status-warning",
    down: "status-error",
    unknown: "",
    not_configured: "status-info",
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
            <CardHeader className="flex items-start justify-between gap-2">
                <div className="min-w-0">
                    <CardTitle as="h3">{title}</CardTitle>
                    <Badge className="mt-2" variant={STATUS_VARIANTS[status]}>
                        {status.replaceAll("_", " ")}
                    </Badge>
                </div>
                <div
                    className={cn(
                        "grid size-10 shrink-0 place-items-center rounded-md bg-muted text-muted-foreground",
                        ICON_TONES[status],
                    )}
                >
                    {icon}
                </div>
            </CardHeader>
            <CardContent className="flex flex-1 flex-col gap-2">
                {metric && <p className="tabular-nums break-words">{metric}</p>}
                <p className="flex-1 break-words text-xs/4 text-muted-foreground">{detail}</p>
                {checkedAt && <span className="text-xs text-muted-foreground">Checked {checkedAt}</span>}
            </CardContent>
        </Card>
    );
}
