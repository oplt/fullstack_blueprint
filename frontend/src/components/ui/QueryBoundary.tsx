import { ErrorState } from "../Feedback";
import { LoadingState } from "../Feedback";
import { Skeleton } from "./skeleton";
import { getQueryErrorMessage } from "../../lib/queryErrors";
type QueryBoundaryProps = {
    isLoading?: boolean;
    isError?: boolean;
    error?: unknown;
    isEmpty?: boolean;
    errorFallback?: string;
    errorTitle?: string;
    severity?: "error" | "warning" | "info" | "success";
    onRetry?: () => void;
    loadingFallback?: React.ReactNode;
    emptyFallback?: React.ReactNode;
    variant?: "inline" | "page";
    children: React.ReactNode;
};
export function QueryErrorAlert({
    error,
    fallback = "Failed to load data.",
    title,
    onRetry,
}: {
    error: unknown;
    fallback?: string;
    title?: string;
    onRetry?: () => void;
}) {
    if (!error) return null;
    return (
        <ErrorState
            title={title}
            description={getQueryErrorMessage(error, fallback)}
            actionLabel="Retry"
            onRetry={onRetry}
        />
    );
}
function QueryLoading({ loadingFallback, variant }: Pick<QueryBoundaryProps, "loadingFallback" | "variant">) {
    return loadingFallback ? (
        <div role="status" aria-busy="true" aria-live="polite">
            {loadingFallback}
        </div>
    ) : variant === "page" ? (
        <LoadingState label="Loading" className="flex min-h-[40vh] items-center justify-center" />
    ) : (
        <div role="status" aria-busy="true" aria-live="polite">
            <Skeleton className="w-full" />
        </div>
    );
}
export function QueryBoundary({
    isLoading,
    isError,
    error,
    isEmpty,
    errorFallback = "Failed to load data.",
    errorTitle,
    onRetry,
    loadingFallback,
    emptyFallback,
    variant,
    children,
}: QueryBoundaryProps) {
    if (isLoading) return <QueryLoading loadingFallback={loadingFallback} variant={variant} />;
    if (isError)
        return (
            <ErrorState
                title={errorTitle}
                description={getQueryErrorMessage(error, errorFallback)}
                actionLabel="Retry"
                onRetry={onRetry}
            />
        );
    if (isEmpty)
        return emptyFallback ? (
            <>{emptyFallback}</>
        ) : (
            <div
                role="status"
                className="rounded-lg border border-information/30 bg-link-soft p-4 text-sm/5 text-link-text"
            >
                Nothing to show yet. Check filters or complete the previous step, then retry.
            </div>
        );
    return <>{children}</>;
}
