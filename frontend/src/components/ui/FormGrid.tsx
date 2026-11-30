import type { ReactNode } from "react";
import { cn } from "@/lib/utils";
type FormGridColumns = "1" | "2" | "3" | "4" | "6-6" | "4-4-4" | "8-4" | "4-8" | "3-9" | "9-3";
type FormGridProps = { children: ReactNode; columns?: FormGridColumns; className?: string };
const formGridClass: Record<FormGridColumns, string> = {
    "1": "grid-cols-1",
    "2": "grid-cols-1 @min-[640px]/page-content:grid-cols-2",
    "3": "grid-cols-1 @min-[640px]/page-content:grid-cols-2 @min-[960px]/page-content:grid-cols-3",
    "4": "grid-cols-1 @min-[640px]/page-content:grid-cols-2 @min-[960px]/page-content:grid-cols-3 @min-[1200px]/page-content:grid-cols-4",
    "6-6": "grid-cols-1 @min-[640px]/page-content:grid-cols-2",
    "4-4-4": "grid-cols-1 @min-[640px]/page-content:grid-cols-2 @min-[960px]/page-content:grid-cols-3",
    "8-4": "grid-cols-1 @min-[640px]/page-content:grid-cols-2 @min-[960px]/page-content:[grid-template-columns:minmax(0,2fr)_minmax(0,1fr)]",
    "4-8": "grid-cols-1 @min-[640px]/page-content:grid-cols-2 @min-[960px]/page-content:[grid-template-columns:minmax(0,1fr)_minmax(0,2fr)]",
    "3-9": "grid-cols-1 @min-[640px]/page-content:grid-cols-2 @min-[960px]/page-content:[grid-template-columns:minmax(0,1fr)_minmax(0,3fr)]",
    "9-3": "grid-cols-1 @min-[640px]/page-content:grid-cols-2 @min-[960px]/page-content:[grid-template-columns:minmax(0,3fr)_minmax(0,1fr)]",
};

export function FormGrid({ children, columns: count = "4-4-4", className }: FormGridProps) {
    return (
        <div
            className={cn("grid w-full min-w-0 items-start gap-3", formGridClass[count], className)}
            data-columns={count}
        >
            {children}
        </div>
    );
}
