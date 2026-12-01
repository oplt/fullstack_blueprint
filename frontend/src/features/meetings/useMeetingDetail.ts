import { useEffect } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";

import { queryKeys } from "@/lib/queryKeys";

import { getLatestMeetingAnalysis, getMeeting, getMeetingTranscript } from "./api";

const ACTIVE_STATUSES = new Set(["recording", "processing", "finalizing", "transcribing", "analyzing"]);

export function useMeetingDetail(meetingId: string | undefined) {
    return useQuery({
        queryKey: queryKeys.meetings.detail(meetingId ?? ""),
        queryFn: ({ signal }) => getMeeting(meetingId!, { signal }),
        enabled: Boolean(meetingId),
        refetchInterval: (query) => (ACTIVE_STATUSES.has(query.state.data?.status ?? "") ? 4_000 : false),
    });
}

export function useMeetingTranscript(meetingId: string | undefined, enabled: boolean) {
    return useQuery({
        queryKey: queryKeys.meetings.transcript(meetingId ?? ""),
        queryFn: ({ signal }) => getMeetingTranscript(meetingId!, { signal }),
        enabled: Boolean(meetingId) && enabled,
        retry: false,
        staleTime: 30_000,
    });
}

export function useMeetingAnalysis(meetingId: string | undefined) {
    const queryClient = useQueryClient();
    const query = useQuery({
        queryKey: queryKeys.meetings.analysis(meetingId ?? ""),
        queryFn: ({ signal }) => getLatestMeetingAnalysis(meetingId!, { signal }),
        enabled: Boolean(meetingId),
        refetchInterval: (query) => {
            const status = query.state.data?.status;
            return status === "queued" || status === "running" || status === "retry" ? 3_000 : false;
        },
    });
    const runId = query.data?.id;
    const status = query.data?.status;
    useEffect(() => {
        if (meetingId && runId && status && ["completed", "failed", "cancelled"].includes(status)) {
            void queryClient.invalidateQueries({ queryKey: queryKeys.meetings.detail(meetingId), exact: true });
            void queryClient.invalidateQueries({ queryKey: queryKeys.meetings.transcript(meetingId), exact: true });
        }
    }, [meetingId, queryClient, runId, status]);
    return query;
}
