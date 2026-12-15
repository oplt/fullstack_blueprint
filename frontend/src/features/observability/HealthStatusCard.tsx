import type { ReactNode } from "react";
import { ExternalLink } from "lucide-react";
import { cn } from "@/lib/utils";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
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
    status?: HealthStatus;
    detail: string;
    metric?: string | null;
    lastCheckedAt?: string | null;
    icon: ReactNode;
    action?: {
        label: string;
        url: string | null;
        allowed: boolean;
        configured: boolean;
        onOpen: (url: string) => void;
    };
};
function formatCheckedAt(value?: string | null) {
    if (!value || !Number.isFinite(Date.parse(value))) return null;
    return new Intl.DateTimeFormat(undefined, { hour: "2-digit", minute: "2-digit", second: "2-digit" }).format(
        new Date(value),
    );
}
export function HealthStatusCard({
    title,
    status,
    detail,
    metric,
    lastCheckedAt,
    icon,
    action,
}: HealthStatusCardProps) {
    const checkedAt = formatCheckedAt(lastCheckedAt);
    const actionDisabled = action && (!action.allowed || !action.configured || !action.url);
    return (
        <Card as="article" size="sm" className="min-h-0">
            <CardHeader className="flex items-start justify-between gap-2">
                <CardTitle as="h3" className="min-w-0">
                    {title}
                </CardTitle>
                <div className="flex shrink-0 items-center gap-2">
                    {status && <Badge variant={STATUS_VARIANTS[status]}>{status.replaceAll("_", " ")}</Badge>}
                    <div
                        className={cn(
                            "grid size-10 shrink-0 place-items-center rounded-md bg-muted text-muted-foreground",
                            status ? ICON_TONES[status] : "",
                        )}
                    >
                        {icon}
                    </div>
                </div>
            </CardHeader>
            <CardContent className="flex flex-1 flex-col gap-2">
                {metric && <p className="tabular-nums break-words">{metric}</p>}
                <p className="flex-1 break-words text-xs/4 text-muted-foreground">{detail}</p>
                {checkedAt && <span className="text-xs text-muted-foreground">Checked {checkedAt}</span>}
                {action && (
                    <Button
                        className="mt-1 w-full"
                        variant="outline"
                        disabled={actionDisabled}
                        onClick={() => {
                            if (action.url) action.onOpen(action.url);
                        }}
                        type="button"
                    >
                        {action.label}
                        <ExternalLink />
                    </Button>
                )}
            </CardContent>
        </Card>
    );
}
