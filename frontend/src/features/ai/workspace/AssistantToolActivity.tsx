import { CheckCircle2, CircleAlert, LoaderCircle, Wrench } from "lucide-react";

import { cn } from "@/lib/utils";
import type { AssistantToolProgress } from "./streamChat";

const ICONS = {
    running: LoaderCircle,
    pending_approval: CircleAlert,
    completed: CheckCircle2,
    failed: CircleAlert,
} as const;

export function AssistantToolActivity({ progress }: { progress: AssistantToolProgress[] }) {
    if (!progress.length) return null;
    return (
        <section
            aria-label="Assistant tool activity"
            aria-live="polite"
            className="flex min-w-0 flex-col gap-1 rounded-lg border border-border bg-muted/20 p-2"
        >
            {progress.map((item) => {
                const Icon = ICONS[item.status];
                return (
                    <div key={item.id} className="flex min-w-0 items-center gap-2 text-xs/4">
                        <Wrench className="size-3 shrink-0 text-muted-foreground" aria-hidden="true" />
                        <span className="min-w-0 flex-1 truncate font-medium">{item.toolIdentifier}</span>
                        <span className="shrink-0 text-muted-foreground">
                            {item.message ?? item.status}
                        </span>
                        <Icon
                            aria-hidden="true"
                            className={cn(
                                "size-3.5 shrink-0",
                                item.status === "running" && "animate-spin text-link",
                                item.status === "pending_approval" && "text-warning-deep",
                                item.status === "completed" && "text-success",
                                item.status === "failed" && "text-destructive-deep",
                            )}
                        />
                    </div>
                );
            })}
        </section>
    );
}
