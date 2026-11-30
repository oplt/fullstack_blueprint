import type { ReactNode } from "react";
import { cn } from "@/lib/utils";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";

export type ResponsiveCardColumns = 2 | 3 | 4;

type ResponsiveCardGridProps = { children: ReactNode; columns?: ResponsiveCardColumns; className?: string };

const cardGridClass: Record<ResponsiveCardColumns, string> = {
    2: "grid-cols-1 @min-[640px]/page-content:grid-cols-2",
    3: "grid-cols-1 @min-[640px]/page-content:grid-cols-2 @min-[960px]/page-content:grid-cols-3",
    4: "grid-cols-1 @min-[640px]/page-content:grid-cols-2 @min-[960px]/page-content:grid-cols-3 @min-[1200px]/page-content:grid-cols-4",
};

export function ResponsiveCardGrid({ children, columns = 3, className }: ResponsiveCardGridProps) {
    return (
        <div
            className={cn("grid w-full min-w-0 items-stretch gap-3", cardGridClass[columns], className)}
            data-columns={columns}
        >
            {children}
        </div>
    );
}

type SectionCardProps = {
    title?: ReactNode;
    description?: ReactNode;
    action?: ReactNode;
    children: ReactNode;
    variant?: "default" | "subtle" | "outlined" | "flat";
    size?: "default" | "lg";
    compact?: boolean;
    titleAs?: "h2" | "h3" | "h4" | "h5" | "h6";
    className?: string;
    contentClassName?: string;
};

type HeaderProps = Pick<SectionCardProps, "title" | "description" | "action" | "titleAs">;

function SectionCardHeader({ title, description, action, titleAs = "h2" }: HeaderProps) {
    if (!title && !description && !action) return null;
    return (
        <CardHeader className="flex shrink-0 flex-col justify-between gap-2 sm:flex-row sm:items-start">
            {(title || description) && (
                <div className="min-w-0 flex-1">
                    {title && <CardTitle as={titleAs}>{title}</CardTitle>}
                    {description && <CardDescription>{description}</CardDescription>}
                </div>
            )}
            {action && <div className="shrink-0">{action}</div>}
        </CardHeader>
    );
}

export function SectionCard({
    title,
    description,
    action,
    children,
    variant = "default",
    size = "default",
    compact = false,
    titleAs,
    className,
    contentClassName,
}: SectionCardProps) {
    return (
        <Card as="section" size={compact ? "sm" : size} variant={variant} className={cn("min-h-0", className)}>
            <SectionCardHeader title={title} description={description} action={action} titleAs={titleAs} />
            <CardContent className={cn("min-h-0", contentClassName)}>{children}</CardContent>
        </Card>
    );
}
