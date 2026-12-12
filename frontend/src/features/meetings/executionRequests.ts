import { ApiError } from "@/lib/api";
import type { useMeetingActions } from "./useMeetingActions";

const EXECUTION_REQUEST_PREFIX = "blueprint:meeting-execution:v1";

function executionStorageKey(meetingId: string, signature: string) {
    return `${EXECUTION_REQUEST_PREFIX}:${meetingId}:${signature}`;
}

export function readExecutionKey(meetingId: string, signature: string): string | null {
    try {
        return window.localStorage.getItem(executionStorageKey(meetingId, signature));
    } catch {
        return null;
    }
}

export function persistExecutionKey(meetingId: string, signature: string, key: string) {
    try {
        window.localStorage.setItem(executionStorageKey(meetingId, signature), key);
    } catch {
        /* storage is an optimization; the in-memory key still works */
    }
}

export function clearExecutionKey(meetingId: string, signature: string) {
    try {
        window.localStorage.removeItem(executionStorageKey(meetingId, signature));
    } catch {
        /* ignore unavailable storage */
    }
}

export function executionSummary(
    result: Awaited<ReturnType<ReturnType<typeof useMeetingActions>["execute"]["mutateAsync"]>>,
) {
    const outcomes = result.outcomes ?? [];
    const running = outcomes.filter((item) => item.status === "running").length;
    const review = outcomes.filter((item) => item.status === "requires_review").length;
    return `${result.executed.length} executed · ${result.skipped.length} already executed · ${running} in progress · ${review} need review · ${result.failed.length} failed.`;
}

export function executionFailureMessage(error: unknown) {
    return error instanceof ApiError && error.status === 409
        ? "The request or proposal changed. Reload and review before execution; the saved request can be safely retried."
        : "Execution status could not be confirmed. Retry to safely check the same request.";
}

export function hasUncertainOutcome(
    result: Awaited<ReturnType<ReturnType<typeof useMeetingActions>["execute"]["mutateAsync"]>>,
) {
    return (
        result.failed.length > 0 ||
        result.outcomes?.some((item) => item.status === "running" || item.status === "unknown")
    );
}
