import { fireEvent, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { expect, it, vi } from "vitest";

import MeetingDetailPage from "./MeetingDetailPage";

const state = vi.hoisted(() => ({ meetingId: "first" }));
vi.mock("react-router-dom", () => ({
    useParams: () => ({ meetingId: state.meetingId }),
    useSearchParams: () => [new URLSearchParams("tab=ask"), vi.fn()],
    Link: () => null,
}));
vi.mock("./useMeetingDetail", () => ({
    useMeetingDetail: (id: string) => ({
        data: {
            id,
            title: id,
            status: "ready",
            processing: { stage: "transcript_ready", transcript_available: true },
        },
    }),
    useMeetingAnalysis: () => ({}),
}));
vi.mock("./useMeetingActions", () => ({
    useMeetingActions: () => ({ queue: {}, retry: {}, cancel: {} }),
}));
vi.mock("./api", () => ({
    askMeeting: vi.fn(async () => ({ answer: "Answer from first meeting", citations: [] })),
}));
vi.mock("./MeetingAnalysisStatus", () => ({ MeetingAnalysisStatus: () => null }));
vi.mock("./MeetingActionReview", () => ({ MeetingActionReview: () => null }));
vi.mock("./MeetingParticipants", () => ({ MeetingParticipants: () => null }));
vi.mock("./MeetingSummary", () => ({ MeetingSummary: () => null }));
vi.mock("./MeetingDecisions", () => ({ MeetingDecisions: () => null }));
vi.mock("./MeetingTranscript", () => ({ MeetingTranscript: () => null }));
vi.mock("./MeetingRecorder", () => ({ MeetingRecorder: () => null }));

it("clears questions and previous answers when navigating to another meeting", async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const workspace = (
        <QueryClientProvider client={client}>
            <MeetingDetailPage />
        </QueryClientProvider>
    );
    const view = render(workspace);
    fireEvent.change(screen.getByLabelText("Question"), { target: { value: "What did we decide?" } });
    fireEvent.click(screen.getByRole("button", { name: "Ask meeting" }));
    expect(await screen.findByText("Answer from first meeting")).toBeInTheDocument();

    state.meetingId = "second";
    view.rerender(
        <QueryClientProvider client={client}>
            <MeetingDetailPage />
        </QueryClientProvider>,
    );
    expect(screen.getByLabelText("Question")).toHaveValue("");
    expect(screen.queryByText("Answer from first meeting")).not.toBeInTheDocument();
    view.unmount();
    client.clear();
});
