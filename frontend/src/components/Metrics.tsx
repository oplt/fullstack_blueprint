import type { ReactNode } from "react";
import { Card, CardContent, CardHeader } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { ResponsiveCardGrid, type ResponsiveCardColumns } from "./Section";

const statIconToneClass = {
    primary: "bg-primary/10 text-primary",
    secondary: "bg-secondary text-secondary-foreground",
    success: "bg-success-soft text-success-deep",
    warning: "bg-warning-soft text-warning-deep",
    error: "bg-destructive-soft text-destructive-deep",
    info: "bg-information-soft text-information-text",
} as const;

type StatCardProps = {
    label: string;
    value: ReactNode;
    description?: ReactNode;
    icon: ReactNode;
    loading?: boolean;
    dense?: boolean;
    color?: "primary" | "secondary" | "success" | "warning" | "error" | "info";
};

export function StatCard({
    label,
    value,
    description,
    icon,
    loading = false,
    dense = false,
    color = "primary",
}: StatCardProps) {
    return (
        <Card size={dense ? "sm" : "default"} className="min-h-full">
            <CardHeader className="flex items-start justify-between gap-2">
                <span className="text-sm text-muted-foreground">{label}</span>
                <span
                    data-tone={color}
                    className={`grid size-10 place-items-center rounded-lg ${statIconToneClass[color]}`}
                >
                    {icon}
                </span>
            </CardHeader>
            <CardContent>
                {loading ? (
                    <div className="space-y-2">
                        <Skeleton className="h-8 w-28" />
                        <Skeleton className="h-4 w-3/4" />
                    </div>
                ) : (
                    <div className="space-y-1">
                        <div className="truncate text-2xl/8 tracking-[-0.48px] font-semibold [font-variant-numeric:tabular-nums]">
                            {value}
                        </div>
                        {description ? <p className="text-sm text-muted-foreground">{description}</p> : null}
                    </div>
                )}
            </CardContent>
        </Card>
    );
}

type MetricGridProps = { children: ReactNode; columns?: ResponsiveCardColumns; className?: string };

export function MetricGrid({ children, columns = 4, className }: MetricGridProps) {
    return (
        <ResponsiveCardGrid columns={columns} className={className}>
            {children}
        </ResponsiveCardGrid>
    );
}

export function StatCardSkeletonGrid({ count = 4 }: { count?: number }) {
    const columns = count >= 4 ? 4 : count === 3 ? 3 : 2;
    return (
        <MetricGrid columns={columns}>
            {Array.from({ length: count }).map((_, index) => (
                <Skeleton key={index} className="w-full" />
            ))}
        </MetricGrid>
    );
}
