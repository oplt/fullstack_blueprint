import { ApiError, apiFetch, type ApiRequestOptions } from "@/lib/api";
import type {
    ActionProposalResponse,
    AskMeetingResponse,
    MeetingAnalysisRunResponse,
    MeetingCreate,
    MeetingDetail,
    MeetingListResponse,
    MeetingResponse,
} from "@/lib/generated/types";

import type { MeetingTranscript } from "./types";

export async function listMeetings(
    params: { limit?: number; offset?: number; status?: string } = {},
    options?: ApiRequestOptions,
): Promise<MeetingListResponse> {
    const search = new URLSearchParams();
    search.set("limit", String(params.limit ?? 20));
    search.set("offset", String(params.offset ?? 0));
    if (params.status) search.set("status", params.status);
    return apiFetch(`/meetings?${search.toString()}`, options);
}

export async function getMeeting(meetingId: string, options?: ApiRequestOptions): Promise<MeetingDetail> {
    return apiFetch(`/meetings/${encodeURIComponent(meetingId)}`, options);
}

export async function deleteMeeting(meetingId: string): Promise<void> {
    await apiFetch(`/meetings/${encodeURIComponent(meetingId)}`, { method: "DELETE" });
}

export async function createMeeting(payload: MeetingCreate): Promise<MeetingResponse> {
    return apiFetch("/meetings", { method: "POST", body: JSON.stringify(payload) });
}

export async function startMeeting(meetingId: string, signal?: AbortSignal): Promise<MeetingResponse> {
    return apiFetch(`/meetings/${encodeURIComponent(meetingId)}/start`, {
        method: "POST",
        body: JSON.stringify({ consent_acknowledged: true }),
        signal,
    });
}

export async function stopMeeting(meetingId: string): Promise<MeetingResponse> {
    return apiFetch(`/meetings/${encodeURIComponent(meetingId)}/stop`, { method: "POST" });
}

export async function abortMeeting(meetingId: string, deleteAudio = false): Promise<MeetingResponse> {
    return apiFetch(`/meetings/${encodeURIComponent(meetingId)}/abort`, {
        method: "POST",
        body: JSON.stringify({ delete_audio: deleteAudio }),
    });
}

export async function getMeetingTranscript(meetingId: string, options?: ApiRequestOptions): Promise<MeetingTranscript> {
    return apiFetch(`/meetings/${encodeURIComponent(meetingId)}/transcript`, options);
}

export async function reviseMeetingTranscript(
    meetingId: string,
    payload: {
        expected_transcript_version: number;
        text?: string;
        segments?: {
            id: string;
            start_ms: number;
            end_ms: number;
            text: string;
            speaker_id?: string | null;
        }[];
    },
): Promise<{ transcript_id: string; transcript_version: number }> {
    return apiFetch(`/meetings/${encodeURIComponent(meetingId)}/transcript`, {
        method: "PATCH",
        body: JSON.stringify(payload),
    });
}

export async function askMeeting(meetingId: string, question: string): Promise<AskMeetingResponse> {
    return apiFetch(`/meetings/${encodeURIComponent(meetingId)}/ask`, {
        method: "POST",
        body: JSON.stringify({ question }),
    });
}

export async function queueMeetingAnalysis(meetingId: string): Promise<MeetingAnalysisRunResponse> {
    return apiFetch(`/meetings/${encodeURIComponent(meetingId)}/analysis`, { method: "POST" });
}

export async function retryMeetingAnalysis(meetingId: string): Promise<MeetingAnalysisRunResponse> {
    return apiFetch(`/meetings/${encodeURIComponent(meetingId)}/analysis/retry`, { method: "POST" });
}

export async function getLatestMeetingAnalysis(
    meetingId: string,
    options?: ApiRequestOptions,
): Promise<MeetingAnalysisRunResponse | null> {
    try {
        return await apiFetch(`/meetings/${encodeURIComponent(meetingId)}/analysis`, options);
    } catch (error) {
        if (error instanceof ApiError && error.status === 404) {
            return null;
        }
        throw error;
    }
}

export async function cancelMeetingAnalysis(meetingId: string, runId: string): Promise<MeetingAnalysisRunResponse> {
    return apiFetch(`/meetings/${encodeURIComponent(meetingId)}/analysis/${encodeURIComponent(runId)}/cancel`, {
        method: "POST",
    });
}

export async function approveMeetingActions(
    meetingId: string,
    actionIds: string[],
    expectedRevisions: Record<string, number>,
): Promise<ActionProposalResponse[]> {
    return apiFetch(`/meetings/${encodeURIComponent(meetingId)}/actions/approve`, {
        method: "POST",
        body: JSON.stringify({ action_ids: actionIds, expected_revisions: expectedRevisions }),
    });
}

export async function declineMeetingActions(
    meetingId: string,
    actionIds: string[],
    expectedRevisions: Record<string, number>,
): Promise<ActionProposalResponse[]> {
    return apiFetch(`/meetings/${encodeURIComponent(meetingId)}/actions/decline`, {
        method: "POST",
        body: JSON.stringify({ action_ids: actionIds, expected_revisions: expectedRevisions }),
    });
}

export async function updateMeetingAction(
    meetingId: string,
    actionId: string,
    payload: {
        project_id?: string | null;
        expected_revision: number;
        reviewed?: boolean;
        title?: string;
        description?: string | null;
        assignee_id?: string | null;
        due_date?: string | null;
        priority?: "low" | "medium" | "high";
    },
): Promise<ActionProposalResponse> {
    return apiFetch(`/meetings/${encodeURIComponent(meetingId)}/actions/${encodeURIComponent(actionId)}`, {
        method: "PATCH",
        body: JSON.stringify(payload),
    });
}

export async function executeMeetingActions(
    meetingId: string,
    actionIds: string[],
    idempotencyKey: string,
    expectedRevisions: Record<string, number>,
): Promise<{
    executed: ActionProposalResponse[];
    skipped: string[];
    failed: string[];
    outcomes?: {
        action_id: string;
        status: "executed" | "already_executed" | "running" | "failed" | "unknown" | "requires_review";
        error_code?: string | null;
        execution_ref?: string | null;
        retryable: boolean;
    }[];
}> {
    return apiFetch(`/meetings/${encodeURIComponent(meetingId)}/actions/execute`, {
        method: "POST",
        body: JSON.stringify({
            action_ids: actionIds,
            idempotency_key: idempotencyKey,
            expected_revisions: expectedRevisions,
        }),
    });
}

export async function getMeetingSegmentManifest(
    recordingId: string,
    signal?: AbortSignal,
): Promise<{ sequence: number; sha256: string; size_bytes: number }[]> {
    return apiFetch(`/speech/recordings/${encodeURIComponent(recordingId)}/segments`, { signal });
}

/** Upload captured meeting audio to the server-created recording. */
export async function uploadMeetingSegment(
    recordingId: string,
    blob: Blob,
    sequence = 0,
    signal?: AbortSignal,
): Promise<void> {
    const body = new FormData();
    const extension = blob.type.includes("mp4") ? "m4a" : blob.type.includes("ogg") ? "ogg" : "webm";
    body.append("file", blob, `meeting-segment-${sequence}.${extension}`);
    body.append("sequence", String(sequence));
    body.append("track_id", "track-0");
    await apiFetch(`/speech/recordings/${encodeURIComponent(recordingId)}/segments`, {
        method: "POST",
        body,
        signal,
    });
}

/** Batch existing capture fragments without changing their durable sequence numbers. */
export async function uploadMeetingSegments(
    recordingId: string,
    chunks: { blob: Blob; sequence: number }[],
    signal?: AbortSignal,
): Promise<void> {
    const body = new FormData();
    body.append("start_sequence", String(chunks[0].sequence));
    for (const chunk of chunks) {
        const extension = chunk.blob.type.includes("mp4") ? "m4a" : chunk.blob.type.includes("ogg") ? "ogg" : "webm";
        body.append("files", chunk.blob, `meeting-segment-${chunk.sequence}.${extension}`);
    }
    await apiFetch(`/speech/recordings/${encodeURIComponent(recordingId)}/segments/batch`, {
        method: "POST",
        body,
        signal,
    });
}
