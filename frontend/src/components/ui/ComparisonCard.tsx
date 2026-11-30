import type { ReactNode } from "react";
import { Card, CardContent, CardHeader, CardTitle } from "./card";
import { TrendIndicator } from "./TrendIndicator";
export function ComparisonCard({
    title,
    value,
    comparison,
    description,
    icon,
}: {
    title: string;
    value: ReactNode;
    comparison?: number;
    description?: string;
    icon?: ReactNode;
}) {
    return (
        <Card>
            <CardHeader className="flex items-start justify-between gap-2">
                <div>
                    <p className="text-sm text-muted-foreground">{title}</p>
                    <CardTitle className="mt-2 text-2xl/8 tracking-[-0.48px] font-semibold">{value}</CardTitle>
                </div>
                {icon}
            </CardHeader>
            <CardContent>
                {comparison == null ? null : <TrendIndicator value={comparison} label="vs previous" />}
                {description ? <p className="mt-1 text-xs text-muted-foreground">{description}</p> : null}
            </CardContent>
        </Card>
    );
}
