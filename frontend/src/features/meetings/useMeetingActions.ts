import { useMutation, useQueryClient } from "@tanstack/react-query";

import { ApiError } from "@/lib/api";
import { queryKeys } from "@/lib/queryKeys";

import {
    approveMeetingActions,
    cancelMeetingAnalysis,
    declineMeetingActions,
    executeMeetingActions,
    queueMeetingAnalysis,
    retryMeetingAnalysis,
    updateMeetingAction,
} from "./api";

function useMeetingInvalidation(meetingId: string) {
    const queryClient = useQueryClient();
    return async () => {
        await Promise.all([
            queryClient.invalidateQueries({ queryKey: queryKeys.meetings.detail(meetingId) }),
            queryClient.invalidateQueries({ queryKey: queryKeys.meetings.analysis(meetingId) }),
            queryClient.invalidateQueries({ queryKey: queryKeys.meetings.all }),
        ]);
    };
}

export function useMeetingActions(meetingId: string) {
    const queryClient = useQueryClient();
    const invalidate = useMeetingInvalidation(meetingId);
    const queue = useMutation({
        mutationFn: () => queueMeetingAnalysis(meetingId),
        onSuccess: invalidate,
    });
    const retry = useMutation({
        mutationFn: () => retryMeetingAnalysis(meetingId),
        onSuccess: invalidate,
    });
    const cancel = useMutation({
        mutationFn: (runId: string) => cancelMeetingAnalysis(meetingId, runId),
        onSuccess: invalidate,
    });
    const approve = useMutation({
        mutationFn: ({ actionIds, revisions }: { actionIds: string[]; revisions: Record<string, number> }) =>
            approveMeetingActions(meetingId, actionIds, revisions),
        onSuccess: invalidate,
        onError: (error) => {
            if (error instanceof ApiError && error.status === 409) void invalidate();
        },
    });
    const decline = useMutation({
        mutationFn: ({ actionIds, revisions }: { actionIds: string[]; revisions: Record<string, number> }) =>
            declineMeetingActions(meetingId, actionIds, revisions),
        onSuccess: invalidate,
        onError: (error) => {
            if (error instanceof ApiError && error.status === 409) void invalidate();
        },
    });
    const update = useMutation({
        mutationFn: ({ actionId, payload }: { actionId: string; payload: Parameters<typeof updateMeetingAction>[2] }) =>
            updateMeetingAction(meetingId, actionId, payload),
        onSuccess: invalidate,
        onError: (error) => {
            if (error instanceof ApiError && error.status === 409) void invalidate();
        },
    });
    const execute = useMutation({
        mutationFn: ({
            actionIds,
            revisions,
            idempotencyKey,
        }: {
            actionIds: string[];
            revisions: Record<string, number>;
            idempotencyKey: string;
        }) => executeMeetingActions(meetingId, actionIds, idempotencyKey, revisions),
        onSuccess: async (result) => {
            await invalidate();
            if (
                result.executed.length ||
                result.skipped.length ||
                result.outcomes?.some((item) => item.status === "already_executed")
            ) {
                await queryClient.invalidateQueries({ queryKey: queryKeys.projects.all });
            }
        },
        onError: (error) => {
            if (error instanceof ApiError && error.status === 409) void invalidate();
        },
    });
    return { queue, retry, cancel, approve, decline, execute, update };
}
