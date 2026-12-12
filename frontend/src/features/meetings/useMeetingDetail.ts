import { useEffect, useRef } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";

import { queryKeys } from "@/lib/queryKeys";

import { getLatestMeetingAnalysis, getMeeting, getMeetingTranscript } from "./api";

const ACTIVE_STATUSES = new Set(["recording", "processing", "finalizing", "transcribing", "analyzing"]);
const ACTIVE_ANALYSIS_STATUSES = new Set(["queued", "running", "retry"]);
const ANALYSIS_DISCOVERY_MS = 15_000;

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

export function useMeetingAnalysis(meetingId: string | undefined, meetingStatus?: string) {
    const queryClient = useQueryClient();
    const previousMeetingStatus = useRef<string | undefined>(undefined);
    const discovery = useRef<{ meetingId: string; until: number } | null>(null);
    function refreshInterval(status: string | undefined, hasRun: boolean) {
        if ((status && ACTIVE_ANALYSIS_STATUSES.has(status)) || meetingStatus === "processing") return 3_000;
        if (!meetingId || meetingStatus !== "ready" || hasRun) {
            discovery.current = null;
            return false;
        }
        if (discovery.current?.meetingId !== meetingId) {
            discovery.current = { meetingId, until: Date.now() + ANALYSIS_DISCOVERY_MS };
        }
        return Date.now() < discovery.current.until ? 3_000 : false;
    }
    const query = useQuery({
        queryKey: queryKeys.meetings.analysis(meetingId ?? ""),
        queryFn: ({ signal }) => getLatestMeetingAnalysis(meetingId!, { signal }),
        enabled: Boolean(meetingId),
        refetchInterval: (query) => refreshInterval(query.state.data?.status, Boolean(query.state.data)),
    });
    const runId = query.data?.id;
    const status = query.data?.status;
    useEffect(() => {
        const previous = previousMeetingStatus.current;
        previousMeetingStatus.current = meetingStatus;
        if (
            meetingId &&
            previous &&
            previous !== meetingStatus &&
            (meetingStatus === "processing" || meetingStatus === "ready" || meetingStatus === "completed")
        ) {
            void queryClient.invalidateQueries({ queryKey: queryKeys.meetings.analysis(meetingId), exact: true });
        }
    }, [meetingId, meetingStatus, queryClient]);
    useEffect(() => {
        if (meetingId && runId && status && ["completed", "failed", "cancelled"].includes(status)) {
            void queryClient.invalidateQueries({ queryKey: queryKeys.meetings.detail(meetingId), exact: true });
            void queryClient.invalidateQueries({ queryKey: queryKeys.meetings.transcript(meetingId), exact: true });
        }
    }, [meetingId, queryClient, runId, status]);
    return query;
}
