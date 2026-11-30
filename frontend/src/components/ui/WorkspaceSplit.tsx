import type { ReactNode } from "react";

import { cn } from "@/lib/utils";
import { splitRatioClass, type WorkspaceSplitRatio, type WorkspaceSplitSideFrom } from "@/components/layoutConfig";

type WorkspaceSplitProps = {
    main: ReactNode;
    side?: ReactNode;
    ratio?: WorkspaceSplitRatio;
    sideFrom?: WorkspaceSplitSideFrom;
    className?: string;
};

export function WorkspaceSplit({ main, side, ratio = "8-4", sideFrom = "lg", className }: WorkspaceSplitProps) {
    const columns = side ? splitRatioClass[ratio][sideFrom] : undefined;
    return (
        <div
            className={cn("grid w-full min-w-0 grid-cols-1 gap-[var(--layout-gap,0.75rem)]", columns, className)}
            data-side-from={side ? sideFrom : undefined}
            data-ratio={ratio}
        >
            <section className="min-w-0">{main}</section>
            {side ? <aside className="min-w-0">{side}</aside> : null}
        </div>
    );
}
