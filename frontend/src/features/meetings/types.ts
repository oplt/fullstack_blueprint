import type {
    ActionProposalResponse,
    DecisionResponse,
    MeetingAnalysisRunResponse,
    MeetingDetail,
    MeetingProcessingStatus,
    ParticipantResponse,
} from "@/lib/generated/types";

export type MeetingFull = MeetingDetail;
export type MeetingAnalysisRun = MeetingAnalysisRunResponse;
export type MeetingProcessing = MeetingProcessingStatus;
export type MeetingDecision = DecisionResponse;
export type MeetingAction = ActionProposalResponse;
export type MeetingParticipant = ParticipantResponse;

export type MeetingTab = "overview" | "transcript" | "decisions" | "actions" | "ask";

type MeetingTranscriptSegment = {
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
    raw_text: string | null;
    raw_version: number | null;
    corrected: boolean;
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
