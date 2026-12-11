import { renderHook, act, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { describe, expect, it, vi } from "vitest";
import { useMeetingRecorder } from "./useMeetingRecorder";
const mocks = vi.hoisted(() => ({
    upload: vi.fn(),
    stop: vi.fn(),
    audio: null as Blob | null,
    reset: vi.fn(),
    list: vi.fn(async () => []),
    scope: vi.fn(),
}));
vi.mock("./api", () => ({ startMeeting: vi.fn(), stopMeeting: mocks.stop, uploadMeetingSegment: mocks.upload }));
vi.mock("@/shared/speech/useAudioRecorder", () => ({
    useAudioRecorder: (_limits: unknown, options: { recoveryScope?: string }) => {
        mocks.scope(options.recoveryScope);
        return {
            audio: mocks.audio,
            status: "recorded",
            elapsedMs: 1000,
            listRecoveries: mocks.list,
            reset: mocks.reset,
            stop: vi.fn(),
            waveformRef: { current: null },
        };
    },
}));
describe("meeting recording upload recovery", () => {
    it("isolates local recovery by authenticated user and meeting", () => {
        const client = new QueryClient();
        renderHook(() => useMeetingRecorder("meeting", null, "user-1"), {
            wrapper: ({ children }: { children: ReactNode }) => (
                <QueryClientProvider client={client}>{children}</QueryClientProvider>
            ),
        });
        expect(mocks.scope).toHaveBeenCalledWith("user:user-1:meeting:meeting");
    });
    it("uploads recovered audio against the current server recording without another stop", async () => {
        mocks.audio = new Blob(["recovered"], { type: "audio/mp4" });
        mocks.upload.mockResolvedValue(undefined);
        mocks.stop.mockResolvedValue({});
        const client = new QueryClient();
        const { result, rerender } = renderHook(({ recordingId }) => useMeetingRecorder("meeting", recordingId), {
            initialProps: { recordingId: null as string | null },
            wrapper: ({ children }: { children: ReactNode }) => (
                <QueryClientProvider client={client}>{children}</QueryClientProvider>
            ),
        });
        rerender({ recordingId: "recording" });
        await act(async () => {
            await result.current.retryUpload();
        });
        await waitFor(() => expect(mocks.upload).toHaveBeenCalled());
        expect(mocks.upload.mock.calls[0][1].type).toBe("audio/mp4");
    });
});
