import { renderHook, act, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { createHash, webcrypto } from "node:crypto";
import { ApiError } from "@/lib/api";
import { abortMeeting, getMeeting, startMeeting } from "./api";
import { useMeetingRecorder } from "./useMeetingRecorder";
const mocks = vi.hoisted(() => ({
    upload: vi.fn(),
    batch: vi.fn(),
    stop: vi.fn(),
    stopCapture: vi.fn(),
    audio: null as Blob | null,
    status: "recorded" as "idle" | "recording" | "recorded",
    reset: vi.fn(),
    list: vi.fn(async () => []),
    manifest: vi.fn(async () => [] as { sequence: number; sha256: string; size_bytes: number }[]),
    recoveryUpload: vi.fn(async () => ({ chunks: [] as { blob: Blob; sequence: number }[], complete: true })),
    recoverRecording: vi.fn(async () => true),
    startCapture: vi.fn(async () => true),
    onChunk: null as null | ((blob: Blob, sequence: number) => void),
    scope: vi.fn(),
}));
vi.mock("./api", () => ({
    startMeeting: vi.fn(),
    getMeeting: vi.fn(),
    stopMeeting: mocks.stop,
    uploadMeetingSegment: mocks.upload,
    uploadMeetingSegments: mocks.batch,
    getMeetingSegmentManifest: mocks.manifest,
    abortMeeting: vi.fn(),
}));
vi.mock("@/shared/speech/useAudioRecorder", () => ({
    useAudioRecorder: (
        _limits: unknown,
        options: { recoveryScope?: string; onChunk: (blob: Blob, sequence: number) => void },
    ) => {
        mocks.scope(options.recoveryScope);
        mocks.onChunk = options.onChunk;
        return {
            audio: mocks.audio,
            status: mocks.status,
            elapsedMs: 1000,
            listRecoveries: mocks.list,
            recoveryUpload: mocks.recoveryUpload,
            recoverRecording: mocks.recoverRecording,
            start: mocks.startCapture,
            reset: mocks.reset,
            stop: mocks.stopCapture,
            waveformRef: { current: null },
        };
    },
}));
describe("meeting recording upload recovery", () => {
    beforeEach(() => {
        vi.clearAllMocks();
        mocks.batch.mockResolvedValue(undefined);
        mocks.audio = null;
        mocks.status = "recorded";
        mocks.startCapture.mockResolvedValue(true);
        vi.mocked(getMeeting).mockResolvedValue({
            id: "meeting",
            title: "Meeting",
            status: "recording",
            processing: { stage: "recording" },
            created_at: new Date().toISOString(),
            recording_id: "recording",
            participants: [],
            decisions: [],
            actions: [],
            unresolved_commitments: [],
        });
    });
    it("does not replay a whole recovered blob over existing segments", async () => {
        mocks.manifest.mockResolvedValueOnce([{ sequence: 0, sha256: "old", size_bytes: 3 }]);
        mocks.recoveryUpload.mockResolvedValueOnce({ chunks: [], complete: false });
        const client = new QueryClient();
        const { result } = renderHook(() => useMeetingRecorder("meeting", "recording"), {
            wrapper: ({ children }: { children: ReactNode }) => (
                <QueryClientProvider client={client}>{children}</QueryClientProvider>
            ),
        });
        await act(async () => {
            expect(await result.current.recover("capture")).toBe(false);
        });
        expect(result.current.error).toContain("cannot safely resume");
        expect(mocks.recoverRecording).not.toHaveBeenCalled();
        expect(mocks.upload).not.toHaveBeenCalled();
    });
    it("refuses recovery when the server recording differs from the displayed recording", async () => {
        vi.mocked(getMeeting).mockResolvedValueOnce({
            id: "meeting",
            title: "Meeting",
            status: "recording",
            processing: { stage: "recording" },
            created_at: new Date().toISOString(),
            recording_id: "new-recording",
            participants: [],
            decisions: [],
            actions: [],
            unresolved_commitments: [],
        });
        const client = new QueryClient();
        const { result } = renderHook(() => useMeetingRecorder("meeting", "old-recording"), {
            wrapper: ({ children }: { children: ReactNode }) => (
                <QueryClientProvider client={client}>{children}</QueryClientProvider>
            ),
        });
        await act(async () => {
            expect(await result.current.recover("capture")).toBe(false);
        });
        expect(result.current.error).toContain("recording changed");
        expect(mocks.manifest).not.toHaveBeenCalled();
        expect(mocks.upload).not.toHaveBeenCalled();
    });
    it("does not start another capture while recovery is checking the server recording", async () => {
        let releaseMeeting: () => void = () => undefined;
        vi.mocked(getMeeting).mockImplementationOnce(
            () =>
                new Promise((resolve) => {
                    releaseMeeting = () =>
                        resolve({
                            id: "meeting",
                            title: "Meeting",
                            status: "recording",
                            processing: { stage: "recording" },
                            created_at: new Date().toISOString(),
                            recording_id: "recording",
                            participants: [],
                            decisions: [],
                            actions: [],
                            unresolved_commitments: [],
                        });
                }),
        );
        const client = new QueryClient();
        const { result } = renderHook(() => useMeetingRecorder("meeting", "recording"), {
            wrapper: ({ children }: { children: ReactNode }) => (
                <QueryClientProvider client={client}>{children}</QueryClientProvider>
            ),
        });
        let recovering: Promise<boolean> = Promise.resolve(false);
        await act(async () => {
            recovering = result.current.recover("capture");
            await Promise.resolve();
        });
        await act(async () => {
            await result.current.start();
            expect(await result.current.recover("capture")).toBe(false);
        });
        expect(mocks.startCapture).not.toHaveBeenCalled();
        expect(startMeeting).not.toHaveBeenCalled();
        await act(async () => {
            releaseMeeting();
            expect(await recovering).toBe(true);
        });
    });
    it("resumes only missing chunks after validating uploaded audio", async () => {
        const first = Object.assign(new Blob(["first"], { type: "audio/webm" }), {
            arrayBuffer: async () => new TextEncoder().encode("first").buffer,
        });
        const second = new Blob(["second"], { type: "audio/webm" });
        vi.stubGlobal("crypto", webcrypto);
        mocks.manifest.mockResolvedValueOnce([
            { sequence: 0, sha256: createHash("sha256").update("first").digest("hex"), size_bytes: first.size },
        ]);
        mocks.recoveryUpload.mockResolvedValueOnce({
            chunks: [
                { blob: first, sequence: 0 },
                { blob: second, sequence: 1 },
            ],
            complete: true,
        });
        mocks.upload.mockResolvedValue(undefined);
        mocks.stop.mockResolvedValue({});
        const client = new QueryClient();
        const { result, rerender } = renderHook(() => useMeetingRecorder("meeting", "recording"), {
            wrapper: ({ children }: { children: ReactNode }) => (
                <QueryClientProvider client={client}>{children}</QueryClientProvider>
            ),
        });
        try {
            let recovered = false;
            await act(async () => {
                recovered = await result.current.recover("capture");
            });
            expect(recovered).toBe(true);
            mocks.audio = new Blob(["firstsecond"], { type: "audio/webm" });
            rerender();
            await waitFor(() =>
                expect(mocks.upload).toHaveBeenCalledWith("recording", second, 1, expect.any(AbortSignal)),
            );
            expect(mocks.upload).toHaveBeenCalledTimes(1);
        } finally {
            vi.unstubAllGlobals();
        }
    });
    it("isolates local recovery by authenticated user and meeting", () => {
        const client = new QueryClient();
        renderHook(() => useMeetingRecorder("meeting", null, "user-1"), {
            wrapper: ({ children }: { children: ReactNode }) => (
                <QueryClientProvider client={client}>{children}</QueryClientProvider>
            ),
        });
        expect(mocks.scope).toHaveBeenCalledWith("user:user-1:meeting:meeting");
    });
    it("queues early chunks until the recording manifest is verified", async () => {
        const chunk = new Blob(["early"], { type: "audio/webm" });
        let releaseManifest: (value: []) => void = () => undefined;
        mocks.manifest.mockImplementationOnce(
            () =>
                new Promise((resolve) => {
                    releaseManifest = resolve;
                }),
        );
        vi.mocked(startMeeting).mockResolvedValueOnce({
            id: "meeting",
            title: "Meeting",
            status: "recording",
            created_at: new Date().toISOString(),
            recording_id: "recording",
        });
        mocks.upload.mockResolvedValue(undefined);
        const client = new QueryClient();
        const { result } = renderHook(() => useMeetingRecorder("meeting", "old-recording"), {
            wrapper: ({ children }: { children: ReactNode }) => (
                <QueryClientProvider client={client}>{children}</QueryClientProvider>
            ),
        });
        let starting: Promise<void> = Promise.resolve();
        await act(async () => {
            starting = result.current.start();
            await Promise.resolve();
        });
        mocks.onChunk?.(chunk, 0);
        expect(mocks.upload).not.toHaveBeenCalled();
        await act(async () => {
            releaseManifest([]);
            await starting;
        });
        await waitFor(() => expect(mocks.upload).toHaveBeenCalledWith("recording", chunk, 0, expect.any(AbortSignal)));
    });
    it("batches later capture fragments without changing their sequence or bytes", async () => {
        mocks.status = "idle";
        mocks.upload.mockResolvedValue(undefined);
        mocks.batch.mockRejectedValueOnce(new Error("Acknowledgment lost"));
        vi.mocked(startMeeting).mockResolvedValueOnce({
            id: "meeting",
            title: "Meeting",
            status: "recording",
            created_at: new Date().toISOString(),
            recording_id: "recording",
        });
        const client = new QueryClient();
        const { result } = renderHook(() => useMeetingRecorder("meeting", null), {
            wrapper: ({ children }: { children: ReactNode }) => (
                <QueryClientProvider client={client}>{children}</QueryClientProvider>
            ),
        });
        await act(async () => result.current.start());
        const chunks = Array.from({ length: 6 }, (_, index) => new Blob([`audio-${index}`], { type: "audio/webm" }));
        act(() => chunks.forEach((chunk, sequence) => mocks.onChunk?.(chunk, sequence)));

        await waitFor(() => expect(mocks.batch).toHaveBeenCalledTimes(2));
        expect(mocks.upload.mock.calls[0]?.slice(0, 3)).toEqual(["recording", chunks[0], 0]);
        expect(mocks.batch.mock.calls[0]?.[0]).toBe("recording");
        expect(mocks.batch.mock.calls[0]?.[1]).toEqual(
            chunks.slice(1).map((blob, index) => ({ blob, sequence: index + 1 })),
        );
        expect(mocks.batch.mock.calls[1]?.[1]).toEqual(mocks.batch.mock.calls[0]?.[1]);
    });

    it("reduces upload requests across a synthetic minute of one-second fragments", async () => {
        mocks.status = "idle";
        mocks.upload.mockResolvedValue(undefined);
        vi.mocked(startMeeting).mockResolvedValueOnce({
            id: "meeting",
            title: "Meeting",
            status: "recording",
            created_at: new Date().toISOString(),
            recording_id: "recording",
        });
        const client = new QueryClient();
        const { result, unmount } = renderHook(() => useMeetingRecorder("meeting", null), {
            wrapper: ({ children }: { children: ReactNode }) => (
                <QueryClientProvider client={client}>{children}</QueryClientProvider>
            ),
        });
        await act(async () => result.current.start());
        vi.useFakeTimers();
        try {
            for (let sequence = 0; sequence < 60; sequence += 1) {
                await act(async () => {
                    mocks.onChunk?.(new Blob(["audio"], { type: "audio/webm" }), sequence);
                    await vi.advanceTimersByTimeAsync(1_000);
                });
            }
            expect(mocks.upload.mock.calls.length + mocks.batch.mock.calls.length).toBeLessThanOrEqual(16);
            expect(mocks.stopCapture).not.toHaveBeenCalled();
        } finally {
            unmount();
            vi.useRealTimers();
        }
    });

    it("does not replace an active upload session with a second capture", async () => {
        mocks.status = "idle";
        vi.mocked(startMeeting).mockResolvedValueOnce({
            id: "meeting",
            title: "Meeting",
            status: "recording",
            created_at: new Date().toISOString(),
            recording_id: "recording",
        });
        const client = new QueryClient();
        const { result } = renderHook(() => useMeetingRecorder("meeting", null), {
            wrapper: ({ children }: { children: ReactNode }) => (
                <QueryClientProvider client={client}>{children}</QueryClientProvider>
            ),
        });
        await act(async () => {
            await result.current.start();
        });
        expect(result.current.hasReservation).toBe(true);
        await act(async () => {
            await result.current.start();
        });
        expect(mocks.startCapture).toHaveBeenCalledTimes(1);
        expect(startMeeting).toHaveBeenCalledTimes(1);
    });
    it("uploads an automatic stop that finishes before manifest reconciliation", async () => {
        const chunk = new Blob(["early"], { type: "audio/webm" });
        let releaseManifest: (value: []) => void = () => undefined;
        mocks.manifest.mockImplementationOnce(
            () =>
                new Promise((resolve) => {
                    releaseManifest = resolve;
                }),
        );
        vi.mocked(startMeeting).mockResolvedValueOnce({
            id: "meeting",
            title: "Meeting",
            status: "recording",
            created_at: new Date().toISOString(),
            recording_id: "recording",
        });
        mocks.status = "idle";
        mocks.upload.mockResolvedValue(undefined);
        mocks.stop.mockResolvedValue({});
        const client = new QueryClient();
        const { result, rerender } = renderHook(() => useMeetingRecorder("meeting", null), {
            wrapper: ({ children }: { children: ReactNode }) => (
                <QueryClientProvider client={client}>{children}</QueryClientProvider>
            ),
        });
        let starting: Promise<void> = Promise.resolve();
        await act(async () => {
            starting = result.current.start();
            await Promise.resolve();
        });
        mocks.onChunk?.(chunk, 0);
        mocks.status = "recorded";
        mocks.audio = chunk;
        rerender();
        expect(mocks.stop).not.toHaveBeenCalled();
        await act(async () => {
            releaseManifest([]);
            await starting;
        });
        await waitFor(() => expect(mocks.stop).toHaveBeenCalledTimes(1));
        expect(mocks.upload).toHaveBeenCalledWith("recording", chunk, 0, expect.any(AbortSignal));
    });
    it("does not rearm a permanent upload failure on later chunks", async () => {
        const first = new Blob(["first"], { type: "audio/webm" });
        const second = new Blob(["second"], { type: "audio/webm" });
        mocks.status = "idle";
        mocks.upload.mockRejectedValueOnce(new ApiError({ status: 409, detail: "Conflict", fieldErrors: {} }));
        vi.mocked(startMeeting).mockResolvedValueOnce({
            id: "meeting",
            title: "Meeting",
            status: "recording",
            created_at: new Date().toISOString(),
            recording_id: "recording",
        });
        const client = new QueryClient();
        const { result, rerender } = renderHook(() => useMeetingRecorder("meeting", null), {
            wrapper: ({ children }: { children: ReactNode }) => (
                <QueryClientProvider client={client}>{children}</QueryClientProvider>
            ),
        });
        await act(async () => {
            await result.current.start();
        });
        act(() => {
            mocks.onChunk?.(first, 0);
        });
        await waitFor(() => expect(result.current.error).toContain("Conflict"));
        act(() => {
            mocks.onChunk?.(second, 1);
        });
        expect(mocks.upload).toHaveBeenCalledTimes(1);
        mocks.audio = new Blob([first, second], { type: "audio/webm" });
        mocks.status = "recorded";
        rerender();
        await waitFor(() => expect(result.current.error).toContain("Conflict"));
        expect(mocks.stop).not.toHaveBeenCalled();
    });
    it("clears an upload failure that arrives while cancellation is pending", async () => {
        const chunk = new Blob(["audio"], { type: "audio/webm" });
        let rejectUpload: (error: Error) => void = () => undefined;
        let finishAbort: () => void = () => undefined;
        mocks.status = "idle";
        mocks.upload.mockImplementationOnce(
            () =>
                new Promise((_resolve, reject) => {
                    rejectUpload = reject;
                }),
        );
        vi.mocked(startMeeting).mockResolvedValueOnce({
            id: "meeting",
            title: "Meeting",
            status: "recording",
            created_at: new Date().toISOString(),
            recording_id: "recording",
        });
        vi.mocked(abortMeeting).mockImplementationOnce(
            () =>
                new Promise((resolve) => {
                    finishAbort = () =>
                        resolve({
                            id: "meeting",
                            title: "Meeting",
                            status: "cancelled",
                            created_at: new Date().toISOString(),
                            recording_id: null,
                        });
                }),
        );
        vi.spyOn(window, "confirm").mockReturnValue(true);
        const client = new QueryClient();
        const { result } = renderHook(() => useMeetingRecorder("meeting", null), {
            wrapper: ({ children }: { children: ReactNode }) => (
                <QueryClientProvider client={client}>{children}</QueryClientProvider>
            ),
        });
        try {
            await act(async () => result.current.start());
            act(() => mocks.onChunk?.(chunk, 0));
            await waitFor(() => expect(mocks.upload).toHaveBeenCalledOnce());
            let cancelling: Promise<void> = Promise.resolve();
            act(() => {
                cancelling = result.current.abort();
            });
            await act(async () =>
                rejectUpload(
                    new ApiError({ status: 409, detail: "Recording is no longer accepting audio", fieldErrors: {} }),
                ),
            );
            await waitFor(() => expect(result.current.error).toContain("no longer accepting audio"));
            await act(async () => {
                finishAbort();
                await cancelling;
            });
            expect(result.current.error).toBeFalsy();
        } finally {
            vi.restoreAllMocks();
        }
    });
    it("keeps a reused server reservation when initialization fails", async () => {
        mocks.status = "idle";
        vi.mocked(startMeeting).mockResolvedValueOnce({
            id: "meeting",
            title: "Meeting",
            status: "recording",
            created_at: new Date().toISOString(),
            recording_id: "existing-recording",
        });
        mocks.manifest.mockRejectedValueOnce(new Error("Manifest unavailable"));
        const client = new QueryClient();
        const { result } = renderHook(() => useMeetingRecorder("meeting", null), {
            wrapper: ({ children }: { children: ReactNode }) => (
                <QueryClientProvider client={client}>{children}</QueryClientProvider>
            ),
        });
        await act(async () => {
            await result.current.start();
        });
        expect(result.current.error).toContain("Manifest unavailable");
        expect(mocks.stopCapture).toHaveBeenCalledOnce();
        expect(abortMeeting).not.toHaveBeenCalled();
    });
    it("stops capture when the pending upload queue exceeds its bound", async () => {
        let releaseManifest: (value: []) => void = () => undefined;
        mocks.manifest.mockImplementationOnce(
            () =>
                new Promise((resolve) => {
                    releaseManifest = resolve;
                }),
        );
        vi.mocked(startMeeting).mockResolvedValueOnce({
            id: "meeting",
            title: "Meeting",
            status: "recording",
            created_at: new Date().toISOString(),
            recording_id: "recording",
        });
        mocks.status = "idle";
        const client = new QueryClient();
        const { result } = renderHook(() => useMeetingRecorder("meeting", null), {
            wrapper: ({ children }: { children: ReactNode }) => (
                <QueryClientProvider client={client}>{children}</QueryClientProvider>
            ),
        });
        let starting: Promise<void> = Promise.resolve();
        await act(async () => {
            starting = result.current.start();
            await Promise.resolve();
        });
        const chunk = new Blob([new Uint8Array(8 * 1024 * 1024)], { type: "audio/webm" });
        act(() => {
            for (let sequence = 0; sequence < 5; sequence += 1) mocks.onChunk?.(chunk, sequence);
        });
        expect(mocks.stopCapture).toHaveBeenCalledOnce();
        expect(result.current.error).toContain("upload fell behind");
        expect(mocks.upload).not.toHaveBeenCalled();
        await act(async () => {
            releaseManifest([]);
            await starting;
        });
    });
    it("aborts an in-flight upload on unmount without finalizing", async () => {
        const chunk = new Blob(["audio"], { type: "audio/webm" });
        let releaseUpload: () => void = () => undefined;
        mocks.upload.mockImplementationOnce(
            () =>
                new Promise<void>((resolve) => {
                    releaseUpload = resolve;
                }),
        );
        vi.mocked(startMeeting).mockResolvedValueOnce({
            id: "meeting",
            title: "Meeting",
            status: "recording",
            created_at: new Date().toISOString(),
            recording_id: "recording",
        });
        mocks.status = "idle";
        const client = new QueryClient();
        const { result, unmount } = renderHook(() => useMeetingRecorder("meeting", null), {
            wrapper: ({ children }: { children: ReactNode }) => (
                <QueryClientProvider client={client}>{children}</QueryClientProvider>
            ),
        });
        await act(async () => {
            await result.current.start();
        });
        act(() => {
            mocks.onChunk?.(chunk, 0);
        });
        await waitFor(() => expect(mocks.upload).toHaveBeenCalledOnce());
        const signal = mocks.upload.mock.calls[0]?.[3] as AbortSignal;
        unmount();
        expect(signal.aborted).toBe(true);
        await act(async () => {
            releaseUpload();
            await Promise.resolve();
        });
        expect(mocks.stop).not.toHaveBeenCalled();
    });
    it("does not activate a reservation after unmount while its manifest is pending", async () => {
        let releaseManifest: (value: []) => void = () => undefined;
        mocks.manifest.mockImplementationOnce(
            () =>
                new Promise((resolve) => {
                    releaseManifest = resolve;
                }),
        );
        vi.mocked(startMeeting).mockResolvedValueOnce({
            id: "meeting",
            title: "Meeting",
            status: "recording",
            created_at: new Date().toISOString(),
            recording_id: "recording",
        });
        mocks.status = "idle";
        const client = new QueryClient();
        const { result, unmount } = renderHook(() => useMeetingRecorder("meeting", null), {
            wrapper: ({ children }: { children: ReactNode }) => (
                <QueryClientProvider client={client}>{children}</QueryClientProvider>
            ),
        });
        let starting: Promise<void> = Promise.resolve();
        await act(async () => {
            starting = result.current.start();
            await Promise.resolve();
        });
        mocks.onChunk?.(new Blob(["early"]), 0);
        await waitFor(() => expect(mocks.manifest).toHaveBeenCalledOnce());
        const signal = vi.mocked(startMeeting).mock.calls[0]?.[1];
        unmount();
        expect(signal?.aborted).toBe(true);
        await act(async () => {
            releaseManifest([]);
            await starting;
        });
        expect(mocks.upload).not.toHaveBeenCalled();
        expect(mocks.stop).not.toHaveBeenCalled();
    });
    it("checks server state after a lost stop acknowledgment before clearing local audio", async () => {
        const chunk = new Blob(["audio"], { type: "audio/webm" });
        mocks.status = "idle";
        mocks.upload.mockResolvedValue(undefined);
        mocks.stop.mockRejectedValueOnce(new Error("Connection lost"));
        vi.mocked(getMeeting).mockResolvedValueOnce({
            id: "meeting",
            title: "Meeting",
            status: "processing",
            processing: { stage: "queued" },
            created_at: new Date().toISOString(),
            recording_id: "recording",
            participants: [],
            decisions: [],
            actions: [],
            unresolved_commitments: [],
        });
        vi.mocked(startMeeting).mockResolvedValueOnce({
            id: "meeting",
            title: "Meeting",
            status: "recording",
            created_at: new Date().toISOString(),
            recording_id: "recording",
        });
        const client = new QueryClient();
        const { result, rerender } = renderHook(() => useMeetingRecorder("meeting", null), {
            wrapper: ({ children }: { children: ReactNode }) => (
                <QueryClientProvider client={client}>{children}</QueryClientProvider>
            ),
        });
        await act(async () => {
            await result.current.start();
        });
        act(() => {
            mocks.onChunk?.(chunk, 0);
        });
        mocks.status = "recorded";
        mocks.audio = chunk;
        rerender();
        await waitFor(() => expect(mocks.reset).toHaveBeenCalledOnce());
        expect(mocks.stop).toHaveBeenCalledOnce();
        expect(getMeeting).toHaveBeenCalledWith("meeting");
    });
    it("retries the same bytes and sequence after an uncertain acknowledgment", async () => {
        const chunk = new Blob(["audio"], { type: "audio/webm" });
        mocks.status = "idle";
        mocks.upload.mockRejectedValueOnce(new Error("Connection lost")).mockResolvedValue(undefined);
        vi.mocked(startMeeting).mockResolvedValueOnce({
            id: "meeting",
            title: "Meeting",
            status: "recording",
            created_at: new Date().toISOString(),
            recording_id: "recording",
        });
        const client = new QueryClient();
        const { result, rerender } = renderHook(() => useMeetingRecorder("meeting", null), {
            wrapper: ({ children }: { children: ReactNode }) => (
                <QueryClientProvider client={client}>{children}</QueryClientProvider>
            ),
        });
        await act(async () => {
            await result.current.start();
        });
        act(() => {
            mocks.onChunk?.(chunk, 0);
        });
        mocks.audio = chunk;
        mocks.status = "recorded";
        rerender();
        await waitFor(() => expect(mocks.upload).toHaveBeenCalledTimes(2));
        expect(mocks.upload.mock.calls[0]?.slice(0, 3)).toEqual(["recording", chunk, 0]);
        expect(mocks.upload.mock.calls[1]?.slice(0, 3)).toEqual(["recording", chunk, 0]);
    });
    it("uploads legacy recovered audio only after verifying an empty target", async () => {
        mocks.upload.mockResolvedValue(undefined);
        mocks.stop.mockResolvedValue({});
        const client = new QueryClient();
        const { result, rerender } = renderHook(() => useMeetingRecorder("meeting", "recording"), {
            wrapper: ({ children }: { children: ReactNode }) => (
                <QueryClientProvider client={client}>{children}</QueryClientProvider>
            ),
        });
        await act(async () => {
            await result.current.recover("capture");
        });
        mocks.audio = new Blob(["recovered"], { type: "audio/mp4" });
        rerender();
        await waitFor(() => expect(mocks.upload).toHaveBeenCalled());
        expect(mocks.upload.mock.calls[0][1].type).toBe("audio/mp4");
    });
});
