import { useEffect, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";

import { ApiError } from "@/lib/api";
import type { MeetingAnalysisRunResponse, MeetingProcessingStatus } from "@/lib/generated/types";
import { queryKeys } from "@/lib/queryKeys";

import { getLatestMeetingAnalysis, getMeeting, getMeetingTranscript } from "./api";

const ACTIVE_DETAIL_STAGES = new Set(["recording", "queued", "transcribing"]);
const ANALYSIS_DISCOVERY_MS = 15_000;
const ANALYSIS_POLL_MS: Partial<Record<MeetingAnalysisRunResponse["status"], number>> = {
    queued: 5_000,
    running: 2_000,
    retry: 10_000,
};

function runPollInterval(run: MeetingAnalysisRunResponse) {
    if (run.status === "queued" && Date.now() - Date.parse(run.created_at) > 30_000) return 10_000;
    return ANALYSIS_POLL_MS[run.status] ?? false;
}

type Discovery = { key: string; until: number } | null;

function detailDiscoveryKey(meetingId: string | undefined, processing: MeetingProcessingStatus | undefined) {
    return meetingId && processing?.analysis_expected ? `${meetingId}:${processing.transcript_version}` : null;
}

function detailPollInterval(
    processing: MeetingProcessingStatus | undefined,
    meetingId: string | undefined,
    discovery: { current: Discovery },
) {
    if (ACTIVE_DETAIL_STAGES.has(processing?.stage ?? "")) return 4_000;
    const key = detailDiscoveryKey(meetingId, processing);
    if (!key) return false;
    if (discovery.current?.key !== key) discovery.current = { key, until: Date.now() + ANALYSIS_DISCOVERY_MS };
    return Date.now() < discovery.current.until ? 4_000 : false;
}

export function useMeetingDetail(meetingId: string | undefined) {
    const discovery = useRef<Discovery>(null);
    const [delayedKey, setDelayedKey] = useState<string | null>(null);
    const query = useQuery({
        queryKey: queryKeys.meetings.detail(meetingId ?? ""),
        queryFn: ({ signal }) => getMeeting(meetingId!, { signal }),
        enabled: Boolean(meetingId),
        refetchInterval: (current) => detailPollInterval(current.state.data?.processing, meetingId, discovery),
    });
    const processing = query.data?.processing;
    const discoveryKey = detailDiscoveryKey(meetingId, processing);
    useEffect(() => {
        if (!discoveryKey) {
            discovery.current = null;
            return;
        }
        const timer = window.setTimeout(() => setDelayedKey(discoveryKey), ANALYSIS_DISCOVERY_MS);
        return () => window.clearTimeout(timer);
    }, [discoveryKey]);
    return { ...query, discoveryDelayed: Boolean(discoveryKey && delayedKey === discoveryKey) };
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

function analysisPollInterval(
    run: MeetingAnalysisRunResponse | null | undefined,
    meetingId: string | undefined,
    runId: string | null | undefined,
    discovery: { current: Discovery },
) {
    if (!meetingId || !runId) return false;
    if (run?.id === runId) {
        discovery.current = null;
        return runPollInterval(run);
    }
    const key = `${meetingId}:${runId}`;
    if (discovery.current?.key !== key) discovery.current = { key, until: Date.now() + ANALYSIS_DISCOVERY_MS };
    return Date.now() < discovery.current.until ? 3_000 : false;
}

// eslint-disable-next-line complexity
export function useMeetingAnalysis(meetingId: string | undefined, processing?: MeetingProcessingStatus) {
    const queryClient = useQueryClient();
    const lastTerminal = useRef<string | null>(null);
    const runId =
        processing?.stage === "analyzing" ||
        processing?.stage === "completed" ||
        (processing?.stage === "failed" && processing.retryable) ||
        (processing?.stage === "cancelled" && processing.transcript_available)
            ? processing.analysis_run_id
            : null;
    const discovery = useRef<{ key: string; until: number } | null>(null);
    const query = useQuery({
        queryKey: [...queryKeys.meetings.analysis(meetingId ?? ""), runId ?? ""],
        queryFn: ({ signal }) => getLatestMeetingAnalysis(meetingId!, { signal }),
        enabled: Boolean(meetingId && runId),
        refetchInterval: (current) => analysisPollInterval(current.state.data, meetingId, runId, discovery),
        retry: (count, error) =>
            count < 2 &&
            (!(error instanceof ApiError) || error.status === 408 || error.status === 429 || error.status >= 500),
    });
    const currentRun = query.data?.id === runId ? query.data : null;
    const terminalRunId =
        currentRun && ["completed", "failed", "cancelled"].includes(currentRun.status) ? currentRun.id : null;
    const terminalStatus = terminalRunId ? currentRun?.status : null;
    useEffect(() => {
        if (!meetingId || !terminalRunId || !terminalStatus) return;
        const key = `${meetingId}:${terminalRunId}:${terminalStatus}`;
        if (lastTerminal.current === key) return;
        lastTerminal.current = key;
        void queryClient.invalidateQueries({ queryKey: queryKeys.meetings.detail(meetingId), exact: true });
        void queryClient.invalidateQueries({ queryKey: queryKeys.meetings.transcript(meetingId), exact: true });
    }, [meetingId, queryClient, terminalRunId, terminalStatus]);
    return { ...query, data: currentRun };
}
