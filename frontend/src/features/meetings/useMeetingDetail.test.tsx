import { act, renderHook, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { beforeEach, expect, it, vi } from "vitest";

import { useMeetingAnalysis, useMeetingTranscript } from "./useMeetingDetail";

const mocks = vi.hoisted(() => ({ latest: vi.fn(async () => null), transcript: vi.fn(async () => ({})) }));
vi.mock("./api", () => ({ getLatestMeetingAnalysis: mocks.latest, getMeetingTranscript: mocks.transcript }));

beforeEach(() => mocks.latest.mockClear());

it("fetches the transcript once it becomes available without requesting it during recording", async () => {
    mocks.transcript.mockClear();
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const { rerender } = renderHook(({ available }) => useMeetingTranscript("meeting", available), {
        initialProps: { available: false },
        wrapper: ({ children }: { children: ReactNode }) => (
            <QueryClientProvider client={client}>{children}</QueryClientProvider>
        ),
    });
    expect(mocks.transcript).not.toHaveBeenCalled();
    rerender({ available: true });
    await waitFor(() => expect(mocks.transcript).toHaveBeenCalledTimes(1));
});

it("discovers an analysis run after the meeting finishes transcription", async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const { rerender } = renderHook(({ status }) => useMeetingAnalysis("meeting", status), {
        initialProps: { status: "processing" },
        wrapper: ({ children }: { children: ReactNode }) => (
            <QueryClientProvider client={client}>{children}</QueryClientProvider>
        ),
    });
    await waitFor(() => expect(mocks.latest).toHaveBeenCalledTimes(1));
    rerender({ status: "ready" });
    await waitFor(() => expect(mocks.latest).toHaveBeenCalledTimes(2));
});

it("keeps discovering a delayed automatic run briefly after processing becomes ready", async () => {
    vi.useFakeTimers();
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const { rerender, unmount } = renderHook(({ status }) => useMeetingAnalysis("meeting", status), {
        initialProps: { status: "processing" },
        wrapper: ({ children }: { children: ReactNode }) => (
            <QueryClientProvider client={client}>{children}</QueryClientProvider>
        ),
    });
    await act(async () => {
        await vi.advanceTimersByTimeAsync(0);
    });
    expect(mocks.latest).toHaveBeenCalledTimes(1);
    try {
        await act(async () => {
            await vi.advanceTimersByTimeAsync(3000);
        });
        expect(mocks.latest).toHaveBeenCalledTimes(2);
        rerender({ status: "ready" });
        await act(async () => {
            await vi.advanceTimersByTimeAsync(0);
        });
        const count = mocks.latest.mock.calls.length;
        await act(async () => {
            await vi.advanceTimersByTimeAsync(6000);
        });
        expect(mocks.latest.mock.calls.length).toBeGreaterThan(count);
        await act(async () => {
            await vi.advanceTimersByTimeAsync(20_000);
        });
        const settledCount = mocks.latest.mock.calls.length;
        await act(async () => {
            await vi.advanceTimersByTimeAsync(6_000);
        });
        expect(mocks.latest).toHaveBeenCalledTimes(settledCount);
    } finally {
        unmount();
        client.clear();
        vi.useRealTimers();
    }
});

it("checks briefly for an automatic analysis run when the page first loads ready", async () => {
    vi.useFakeTimers();
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const { unmount } = renderHook(() => useMeetingAnalysis("meeting", "ready"), {
        wrapper: ({ children }: { children: ReactNode }) => (
            <QueryClientProvider client={client}>{children}</QueryClientProvider>
        ),
    });
    try {
        await act(async () => {
            await vi.advanceTimersByTimeAsync(0);
        });
        expect(mocks.latest).toHaveBeenCalledTimes(1);
        await act(async () => {
            await vi.advanceTimersByTimeAsync(3_000);
        });
        expect(mocks.latest).toHaveBeenCalledTimes(2);
        await act(async () => {
            await vi.advanceTimersByTimeAsync(20_000);
        });
        const count = mocks.latest.mock.calls.length;
        await act(async () => {
            await vi.advanceTimersByTimeAsync(10_000);
        });
        expect(mocks.latest).toHaveBeenCalledTimes(count);
    } finally {
        unmount();
        client.clear();
        vi.useRealTimers();
    }
});
