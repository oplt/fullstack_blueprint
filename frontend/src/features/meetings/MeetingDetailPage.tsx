import { Link, useParams, useSearchParams } from "react-router-dom";
import { MeetingAudio } from "./MeetingAudio";
import { Play } from "lucide-react";
import { useMutation } from "@tanstack/react-query";
import { useState } from "react";

import { PageHeader, PageShell, PageTabs, Stack, TabsPanel } from "@/components/PageLayout";
import { SectionCard } from "@/components/Section";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { Skeleton } from "@/components/ui/skeleton";

import { MeetingActionReview } from "./MeetingActionReview";
import { MeetingAnalysisStatus } from "./MeetingAnalysisStatus";
import { MeetingDecisions } from "./MeetingDecisions";
import { MeetingParticipants } from "./MeetingParticipants";
import { MeetingRecorder } from "./MeetingRecorder";
import { MeetingSummary } from "./MeetingSummary";
import { MeetingTranscript } from "./MeetingTranscript";
import type { MeetingTab } from "./types";
import { useMeetingActions } from "./useMeetingActions";
import { useMeetingAnalysis, useMeetingDetail } from "./useMeetingDetail";
import { askMeeting } from "./api";

const TABS: { value: MeetingTab; label: string }[] = [
    { value: "overview", label: "Overview" },
    { value: "transcript", label: "Transcript" },
    { value: "decisions", label: "Decisions" },
    { value: "actions", label: "Actions" },
    { value: "ask", label: "Ask" },
];

export default function MeetingDetailPage() {
    const { meetingId = "" } = useParams();
    return <MeetingWorkspace key={meetingId} meetingId={meetingId} />;
}

// eslint-disable-next-line complexity
function MeetingWorkspace({ meetingId }: { meetingId: string }) {
    const [params, setParams] = useSearchParams();
    const tab: MeetingTab = TABS.find((item) => item.value === params.get("tab"))?.value ?? "overview";
    const setTab = (next: MeetingTab) =>
        setParams((previous) => {
            const value = new URLSearchParams(previous);
            value.set("tab", next);
            return value;
        });
    const meeting = useMeetingDetail(meetingId);
    const analysis = useMeetingAnalysis(meetingId, meeting.data?.processing);
    const { queue, retry, cancel } = useMeetingActions(meetingId);
    const [question, setQuestion] = useState("");
    const ask = useMutation({
        mutationFn: (value: string) => askMeeting(meetingId, value),
    });

    if (meeting.isPending) {
        return (
            <PageShell width="wide">
                <Skeleton className="h-32 w-full rounded-lg" />
                <Skeleton className="h-64 w-full rounded-lg" />
            </PageShell>
        );
    }
    if (!meeting.data) {
        return (
            <PageShell width="wide">
                <p role="alert" className="text-sm/5 text-destructive-deep">
                    This meeting could not be loaded.
                </p>
            </PageShell>
        );
    }
    const detail = meeting.data;
    const processing = detail.processing;
    const analysisRun = analysis.data ?? null;
    const canRecord = detail.status === "scheduled" || detail.status === "recording";
    const busy = queue.isPending || retry.isPending || cancel.isPending;
    const activeAnalysis = analysisRun && ["queued", "running", "retry"].includes(analysisRun.status);
    const operationError = queue.error || retry.error || cancel.error;

    return (
        <PageShell width="wide">
            <PageHeader
                title={detail.title}
                description="Passive meeting workspace. Recording, analysis and action execution have separate states."
                status={<Badge variant="outline">{detail.status}</Badge>}
                primaryAction={
                    activeAnalysis || !processing.transcript_available || processing.analysis_expected ? null : (
                        <Button type="button" disabled={busy} onClick={() => queue.mutate()}>
                            <Play className="size-4" /> Analyze
                        </Button>
                    )
                }
            />
            <Stack>
                {operationError && (
                    <p role="alert" className="text-sm/5 text-destructive-deep">
                        The analysis request could not be completed. Retry when the connection is restored.
                    </p>
                )}
                {(meeting.isError || analysis.isError) && (
                    <p role="alert" className="text-sm/5 text-destructive-deep">
                        Updates are unavailable. Previously loaded results remain visible.
                    </p>
                )}
                {canRecord && <MeetingRecorder meetingId={detail.id} recordingId={detail.recording_id ?? null} />}
                <MeetingAnalysisStatus
                    run={analysisRun}
                    processing={processing}
                    discoveryDelayed={meeting.discoveryDelayed}
                    busy={busy}
                    onRefresh={() => void meeting.refetch()}
                    onRetry={() => void retry.mutate()}
                    onCancel={(runId) => void cancel.mutate(runId)}
                />
                <PageTabs value={tab} onChange={setTab} tabs={TABS} ariaLabel="Meeting sections">
                    <TabsPanel value="overview">
                        <div className="flex flex-col gap-3 pt-2">
                            <MeetingSummary meeting={detail} />
                            {activeAnalysis || analysisRun?.status === "failed" ? (
                                <p role="status" className="text-sm/5 text-muted-foreground">
                                    Showing previous insights.{" "}
                                    {activeAnalysis
                                        ? "Analysis is in progress; proposals are unavailable until it finishes."
                                        : "The latest analysis failed. Review the transcript version before using previous proposals."}
                                </p>
                            ) : null}
                            <SectionCard
                                title="Participants"
                                description="Diarization labels are not verified identities."
                            >
                                <MeetingParticipants participants={detail.participants ?? []} />
                            </SectionCard>
                        </div>
                    </TabsPanel>
                    <TabsPanel value="transcript">
                        <div className="pt-2">
                            <SectionCard
                                title="Transcript"
                                description="Canonical transcript with speaker labels and timestamps."
                            >
                                {detail.recording_id && !canRecord && (
                                    <MeetingAudio recordingId={detail.recording_id} />
                                )}
                                <MeetingTranscript
                                    key={detail.id}
                                    meetingId={detail.id}
                                    available={Boolean(processing.transcript_available)}
                                />
                            </SectionCard>
                        </div>
                    </TabsPanel>
                    <TabsPanel value="decisions">
                        <div className="pt-2">
                            <SectionCard
                                title="Decisions"
                                description="Evidence-backed decisions and their reconciliation status."
                            >
                                <MeetingDecisions meetingId={detail.id} decisions={detail.decisions ?? []} />
                            </SectionCard>
                        </div>
                    </TabsPanel>
                    <TabsPanel value="actions">
                        <div className="pt-2">
                            <SectionCard
                                title="Action proposals"
                                description="Review exact assignee, deadline and target before approving. Execution is separate from approval."
                            >
                                {activeAnalysis || analysisRun?.status === "failed" ? (
                                    <p role="status" className="text-sm/5 text-muted-foreground">
                                        Previous proposals remain visible. Review is disabled while analysis is running;
                                        proposals from an older transcript cannot be executed.
                                    </p>
                                ) : null}
                                <MeetingActionReview
                                    meetingId={detail.id}
                                    actions={detail.actions ?? []}
                                    participants={detail.participants ?? []}
                                    disabled={Boolean(activeAnalysis) || !processing.transcript_available}
                                    transcriptVersion={analysisRun?.transcript_version}
                                    unresolvedCommitments={detail.unresolved_commitments ?? []}
                                />
                            </SectionCard>
                        </div>
                    </TabsPanel>
                    <TabsPanel value="ask">
                        <div className="pt-2">
                            <SectionCard
                                title="Ask this meeting"
                                description="Read-only questions grounded in the canonical finalized transcript."
                            >
                                {!processing.transcript_available ? (
                                    <p className="text-sm/5 text-muted-foreground">
                                        Ask Meeting is unavailable until recording and transcription are finalized.
                                    </p>
                                ) : (
                                    <form
                                        className="flex flex-col gap-3"
                                        onSubmit={(event) => {
                                            event.preventDefault();
                                            if (question.trim()) ask.mutate(question.trim());
                                        }}
                                    >
                                        <label className="flex flex-col gap-1 text-sm/5">
                                            <span className="font-medium">Question</span>
                                            <Textarea
                                                className="min-h-24"
                                                value={question}
                                                maxLength={2000}
                                                onChange={(event) => setQuestion(event.currentTarget.value)}
                                            />
                                        </label>
                                        <Button type="submit" disabled={ask.isPending || !question.trim()}>
                                            {ask.isPending ? "Asking…" : "Ask meeting"}
                                        </Button>
                                    </form>
                                )}
                                {ask.error && (
                                    <p role="alert" className="text-sm/5 text-destructive-deep">
                                        The meeting question could not be answered.
                                    </p>
                                )}
                                {ask.data && (
                                    <div className="mt-3 flex flex-col gap-2" role="status">
                                        <p className="text-sm/5 whitespace-pre-wrap">{ask.data.answer}</p>
                                        {ask.data.mode !== "excerpts" && (
                                            <p className="text-xs text-muted-foreground">Mode: {ask.data.mode}</p>
                                        )}
                                        {(ask.data.citations?.length ?? 0) > 0 && (
                                            <ul className="flex flex-col gap-1">
                                                {(ask.data.citations ?? []).map((citation, index) => {
                                                    const segmentId =
                                                        typeof citation.segment_id === "string"
                                                            ? citation.segment_id
                                                            : null;
                                                    const startMs =
                                                        typeof citation.start_ms === "number"
                                                            ? citation.start_ms
                                                            : null;
                                                    return (
                                                        <li
                                                            key={`${segmentId ?? "citation"}-${index}`}
                                                            className="text-xs/5"
                                                        >
                                                            {segmentId && startMs !== null ? (
                                                                <Link
                                                                    className="text-link underline underline-offset-2"
                                                                    to={`?tab=transcript&segment=${encodeURIComponent(segmentId)}&at=${startMs}`}
                                                                >
                                                                    {typeof citation.text === "string"
                                                                        ? citation.text.slice(0, 240)
                                                                        : "View transcript evidence"}
                                                                </Link>
                                                            ) : (
                                                                <span>
                                                                    {typeof citation.text === "string"
                                                                        ? citation.text
                                                                        : "Transcript evidence"}
                                                                </span>
                                                            )}
                                                        </li>
                                                    );
                                                })}
                                            </ul>
                                        )}
                                    </div>
                                )}
                            </SectionCard>
                        </div>
                    </TabsPanel>
                </PageTabs>
            </Stack>
        </PageShell>
    );
}
