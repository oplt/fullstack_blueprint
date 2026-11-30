import type { ReactNode } from "react";
import { AlertTriangleIcon, Loader2Icon, RefreshCwIcon } from "lucide-react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

type EmptyStateProps = { icon: ReactNode; title: string; description: string; action?: ReactNode };

export function EmptyState({ icon, title, description, action }: EmptyStateProps) {
    return (
        <div className="px-3 py-6 text-center">
            <div className="flex flex-col items-center gap-2">
                <div className="grid size-12 place-items-center text-muted-foreground">{icon}</div>
                <h2 className="text-base/6 font-semibold">{title}</h2>
                <p className="max-w-xl text-sm text-muted-foreground">{description}</p>
                {action ? <div className="pt-1">{action}</div> : null}
            </div>
        </div>
    );
}

export type ErrorStateProps = {
    title?: string;
    description?: string;
    actionLabel?: string;
    onRetry?: () => void;
    className?: string;
};

export function ErrorState({
    title = "Something went wrong",
    description = "We could not load this content. Try again or come back later.",
    actionLabel = "Try again",
    onRetry,
    className,
}: ErrorStateProps) {
    return (
        <section
            role="alert"
            className={cn(
                "flex min-h-32 w-full flex-col items-center justify-center gap-2 rounded-lg border border-destructive/30 bg-destructive-soft p-3 text-center",
                className,
            )}
        >
            <AlertTriangleIcon className="size-5 text-destructive-deep" aria-hidden="true" />
            <h2 className="text-base/6 font-semibold text-foreground">{title}</h2>
            <p className="max-w-md text-sm text-muted-foreground">{description}</p>
            {onRetry && (
                <Button type="button" variant="outline" onClick={onRetry}>
                    <RefreshCwIcon aria-hidden="true" />
                    {actionLabel}
                </Button>
            )}
        </section>
    );
}

export type LoadingStateProps = { label?: string; className?: string; inline?: boolean };

export function LoadingState({ label = "Loading", className, inline = false }: LoadingStateProps) {
    return (
        <div
            role="status"
            aria-live="polite"
            data-inline={inline}
            className={cn("flex items-center justify-center gap-2 text-sm text-muted-foreground", className)}
        >
            <Loader2Icon className="size-4 animate-spin" aria-hidden="true" />
            <span>{label}</span>
        </div>
    );
}
