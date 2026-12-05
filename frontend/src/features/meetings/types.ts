import type {
    ActionProposalResponse,
    DecisionResponse,
    MeetingAnalysisRunResponse,
    MeetingDetail,
    MeetingListResponse,
    MeetingResponse,
    ParticipantResponse,
} from "@/lib/generated/types";

export type Meeting = MeetingResponse;
export type MeetingFull = MeetingDetail;
export type MeetingAnalysisRun = MeetingAnalysisRunResponse;
export type MeetingDecision = DecisionResponse;
export type MeetingAction = ActionProposalResponse;
export type MeetingParticipant = ParticipantResponse;
export type MeetingList = MeetingListResponse;

export type MeetingTab = "overview" | "transcript" | "decisions" | "actions" | "ask";

export type MeetingTranscriptSegment = {
    id: string;
    start_ms: number;
    end_ms: number;
    text: string;
    speaker?: string | null;
    speaker_id?: string | null;
};

export type MeetingTranscript = {
    meeting_id: string;
    recording_id: string;
    transcript_id: string;
    transcript_version: number;
    edited_transcript_id?: string | null;
    text: string;
    canonical_text: string;
    language?: string | null;
    segments: MeetingTranscriptSegment[];
};

export type MeetingEvidence = {
    segment_id?: string;
    speaker?: string | null;
    start_ms?: number | null;
    end_ms?: number | null;
    text?: string | null;
};
