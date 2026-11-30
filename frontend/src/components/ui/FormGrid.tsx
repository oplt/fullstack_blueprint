import type { ReactNode } from "react";
import { cn } from "@/lib/utils";
import { formGridClass, type FormGridColumns } from "@/components/layoutConfig";
type FormGridProps = { children: ReactNode; columns?: FormGridColumns; className?: string };

export function FormGrid({ children, columns: count = "4-4-4", className }: FormGridProps) {
    return (
        <div
            className={cn(
                "grid w-full min-w-0 items-start gap-[var(--layout-gap,0.75rem)]",
                formGridClass[count],
                className,
            )}
            data-columns={count}
        >
            {children}
        </div>
    );
}
