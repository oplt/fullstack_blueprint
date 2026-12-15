import { act, renderHook, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import type { MeetingAnalysisRunResponse, MeetingDetail, MeetingProcessingStatus } from "@/lib/generated/types";

import { useMeetingAnalysis, useMeetingDetail, useMeetingTranscript } from "./useMeetingDetail";

const mocks = vi.hoisted(() => ({
    latest: vi.fn(async (): Promise<MeetingAnalysisRunResponse | null> => null),
    meeting: vi.fn(),
    transcript: vi.fn(async () => ({})),
}));
vi.mock("./api", () => ({
    getLatestMeetingAnalysis: mocks.latest,
    getMeeting: mocks.meeting,
    getMeetingTranscript: mocks.transcript,
}));

function processing(overrides: Partial<MeetingProcessingStatus> = {}): MeetingProcessingStatus {
    return { stage: "queued", transcript_available: false, transcript_version: 0, ...overrides };
}

function wrapper(client: QueryClient) {
    return ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={client}>{children}</QueryClientProvider>
    );
}

beforeEach(() => {
    mocks.latest.mockReset().mockResolvedValue(null);
    mocks.meeting.mockReset();
    mocks.transcript.mockReset().mockResolvedValue({});
});
afterEach(() => vi.useRealTimers());

it("does not request analysis while transcription is queued", async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const { rerender, unmount } = renderHook(({ state }) => useMeetingAnalysis("meeting", state), {
        initialProps: { state: processing() },
        wrapper: wrapper(client),
    });
    await act(async () => Promise.resolve());
    expect(mocks.latest).not.toHaveBeenCalled();

    rerender({ state: processing({ stage: "analyzing", analysis_run_id: "run-1" }) });
    await waitFor(() => expect(mocks.latest).toHaveBeenCalledTimes(1));
    unmount();
    client.clear();
});

it("does not show an analysis run from an older transcript version", async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const { result, unmount } = renderHook(
        () =>
            useMeetingAnalysis(
                "meeting",
                processing({
                    stage: "transcript_ready",
                    transcript_available: true,
                    transcript_version: 2,
                    analysis_run_id: "old-run",
                    analysis_expected: true,
                }),
            ),
        { wrapper: wrapper(client) },
    );
    await act(async () => Promise.resolve());
    expect(mocks.latest).not.toHaveBeenCalled();
    expect(result.current.data).toBeNull();
    unmount();
    client.clear();
});

it("fetches the transcript once available without requesting it during recording", async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const { rerender, unmount } = renderHook(({ available }) => useMeetingTranscript("meeting", available), {
        initialProps: { available: false },
        wrapper: wrapper(client),
    });
    expect(mocks.transcript).not.toHaveBeenCalled();
    rerender({ available: true });
    await waitFor(() => expect(mocks.transcript).toHaveBeenCalledTimes(1));
    unmount();
    client.clear();
});

it("stops analysis polling when the durable run completes", async () => {
    vi.useFakeTimers();
    let status = "running";
    mocks.latest.mockImplementation(async () => ({
        id: "run-1",
        meeting_id: "meeting",
        status,
        stage: status,
        completed_chunks: status === "completed" ? 1 : 0,
        total_chunks: 1,
        created_at: new Date().toISOString(),
    }));
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const { unmount } = renderHook(
        () => useMeetingAnalysis("meeting", processing({ stage: "analyzing", analysis_run_id: "run-1" })),
        { wrapper: wrapper(client) },
    );
    try {
        await act(async () => vi.advanceTimersByTimeAsync(0));
        expect(mocks.latest).toHaveBeenCalledTimes(1);
        status = "completed";
        await act(async () => vi.advanceTimersByTimeAsync(2_000));
        expect(mocks.latest).toHaveBeenCalledTimes(2);
        await act(async () => vi.advanceTimersByTimeAsync(10_000));
        expect(mocks.latest).toHaveBeenCalledTimes(2);
    } finally {
        unmount();
        client.clear();
    }
});

it.each([
    ["queued", 5_000],
    ["retry", 10_000],
])("polls %s analysis at its own interval", async (status, interval) => {
    vi.useFakeTimers();
    mocks.latest.mockResolvedValue({
        id: "run-1",
        meeting_id: "meeting",
        status,
        stage: status,
        completed_chunks: 0,
        total_chunks: 1,
        created_at: new Date().toISOString(),
    });
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const { unmount } = renderHook(
        () => useMeetingAnalysis("meeting", processing({ stage: "analyzing", analysis_run_id: "run-1" })),
        { wrapper: wrapper(client) },
    );
    try {
        await act(async () => vi.advanceTimersByTimeAsync(0));
        await act(async () => vi.advanceTimersByTimeAsync(interval - 1));
        expect(mocks.latest).toHaveBeenCalledTimes(1);
        await act(async () => vi.advanceTimersByTimeAsync(1));
        expect(mocks.latest).toHaveBeenCalledTimes(2);
    } finally {
        unmount();
        client.clear();
    }
});

it("polls detail briefly for a delayed analysis run, then offers manual refresh", async () => {
    vi.useFakeTimers();
    mocks.meeting.mockImplementation(
        async () =>
            ({
                id: "meeting",
                title: "Planning",
                status: "ready",
                created_at: "2026-01-01T00:00:00Z",
                processing: processing({
                    stage: "transcript_ready",
                    transcript_available: true,
                    transcript_version: 1,
                    analysis_expected: true,
                    analysis_run_id: "old-run",
                }),
            }) satisfies MeetingDetail,
    );
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const { result, unmount } = renderHook(() => useMeetingDetail("meeting"), { wrapper: wrapper(client) });
    try {
        await act(async () => vi.advanceTimersByTimeAsync(0));
        expect(mocks.meeting).toHaveBeenCalledTimes(1);
        await act(async () => vi.advanceTimersByTimeAsync(8_000));
        expect(mocks.meeting.mock.calls.length).toBeGreaterThan(1);
        await act(async () => vi.advanceTimersByTimeAsync(20_000));
        expect(result.current.discoveryDelayed).toBe(true);
        const count = mocks.meeting.mock.calls.length;
        await act(async () => vi.advanceTimersByTimeAsync(8_000));
        expect(mocks.meeting).toHaveBeenCalledTimes(count);
    } finally {
        unmount();
        client.clear();
    }
});
