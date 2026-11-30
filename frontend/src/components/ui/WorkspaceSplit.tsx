import type { ReactNode } from "react";
import { cn } from "@/lib/utils";
type WorkspaceSplitRatio = "8-4" | "9-3" | "3-9" | "4-8";
type WorkspaceSplitProps = {
    main: ReactNode;
    side?: ReactNode;
    ratio?: WorkspaceSplitRatio;
    sideFrom?: "md" | "lg" | "xl";
    className?: string;
};
const ratioTracks: Record<WorkspaceSplitRatio, string> = {
    "8-4": "minmax(0,2fr)_minmax(280px,1fr)",
    "9-3": "minmax(0,3fr)_minmax(240px,1fr)",
    "3-9": "minmax(220px,1fr)_minmax(0,3fr)",
    "4-8": "minmax(280px,1fr)_minmax(0,2fr)",
};
const sideBreakpoint = { md: "640px", lg: "960px", xl: "1200px" } as const;

export function WorkspaceSplit({ main, side, ratio = "8-4", sideFrom = "lg", className }: WorkspaceSplitProps) {
    const columns = side
        ? `@min-[${sideBreakpoint[sideFrom]}]/page-content:[grid-template-columns:${ratioTracks[ratio]}]`
        : undefined;
    return (
        <div
            className={cn("grid w-full min-w-0 grid-cols-1 gap-3", columns, className)}
            data-side-from={side ? sideFrom : undefined}
            data-ratio={ratio}
        >
            <section className="min-w-0">{main}</section>
            {side ? <aside className="min-w-0">{side}</aside> : null}
        </div>
    );
}
