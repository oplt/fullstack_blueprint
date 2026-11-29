import { act, renderHook, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "@/lib/api";

const mocks = vi.hoisted(() => {
    const recorderState = {
        status: "idle" as string,
        audio: null as Blob | null,
        elapsedMs: 0,
        error: "",
        reset: vi.fn(),
        start: vi.fn(),
        stop: vi.fn(),
        pause: vi.fn(),
        resume: vi.fn(),
    };
    return {
        recorderState,
        useAudioRecorder: vi.fn(() => ({
            ...recorderState,
            waveformRef: { current: null },
        })),
        transcribe: vi.fn(),
        cancelTranscription: vi.fn(),
    };
});

vi.mock("./useAudioRecorder", () => ({ useAudioRecorder: mocks.useAudioRecorder }));
vi.mock("./useTranscription", () => ({
    useTranscription: () => ({
        transcribe: mocks.transcribe,
        cancel: mocks.cancelTranscription,
        isPending: false,
    }),
}));

import { useInlineVoice } from "./useInlineVoice";

function apiError(status: number) {
    return new ApiError({ status, detail: "failed", fieldErrors: {} });
}

describe("useInlineVoice", () => {
    beforeEach(() => {
        vi.clearAllMocks();
        Object.assign(mocks.recorderState, {
            status: "idle",
            audio: null,
            elapsedMs: 0,
            error: "",
        });
    });

    it("ignores a transcript that resolves after cancellation", async () => {
        let resolveTranscription: (value: unknown) => void = () => undefined;
        mocks.transcribe.mockImplementation(
            () =>
                new Promise((resolve) => {
                    resolveTranscription = resolve;
                }),
        );
        const onTranscript = vi.fn();
        mocks.recorderState.status = "recorded";
        mocks.recorderState.audio = new Blob(["audio"]);

        const { result } = renderHook(() => useInlineVoice(onTranscript));
        await waitFor(() => expect(mocks.transcribe).toHaveBeenCalledTimes(1));

        act(() => result.current.cancel());
        await act(async () => {
            resolveTranscription({ text: "stale text", provider: "test", model: "test" });
        });

        expect(onTranscript).not.toHaveBeenCalled();
        expect(mocks.cancelTranscription).toHaveBeenCalled();
    });

    it("offers retry for transient provider failures", async () => {
        mocks.transcribe.mockRejectedValue(apiError(503));
        mocks.recorderState.status = "recorded";
        mocks.recorderState.audio = new Blob(["audio"]);

        const { result } = renderHook(() => useInlineVoice(vi.fn()));

        await waitFor(() => expect(result.current.canRetry).toBe(true));
        expect(result.current.error).toContain("temporarily unavailable");
    });

    it("does not offer retry for an unsupported format", async () => {
        mocks.transcribe.mockRejectedValue(apiError(415));
        mocks.recorderState.status = "recorded";
        mocks.recorderState.audio = new Blob(["audio"]);

        const { result } = renderHook(() => useInlineVoice(vi.fn()));

        await waitFor(() => expect(result.current.error).toContain("Unsupported recording format"));
        expect(result.current.canRetry).toBe(false);
    });

    it("reuses the same recording when retrying", async () => {
        const blob = new Blob(["audio"]);
        mocks.transcribe
            .mockRejectedValueOnce(apiError(503))
            .mockResolvedValueOnce({ text: "recovered", provider: "test", model: "test" });
        mocks.recorderState.status = "recorded";
        mocks.recorderState.audio = blob;
        const onTranscript = vi.fn();

        const { result } = renderHook(() => useInlineVoice(onTranscript));
        await waitFor(() => expect(result.current.canRetry).toBe(true));

        await act(async () => result.current.retry());

        expect(mocks.transcribe).toHaveBeenCalledTimes(2);
        expect(mocks.transcribe.mock.calls[1][0]).toBe(blob);
        expect(onTranscript).toHaveBeenCalledWith("recovered");
    });

    it("does not insert an empty transcript", async () => {
        mocks.transcribe.mockResolvedValue({ text: "   ", provider: "test", model: "test" });
        mocks.recorderState.status = "recorded";
        mocks.recorderState.audio = new Blob(["audio"]);
        const onTranscript = vi.fn();

        const { result } = renderHook(() => useInlineVoice(onTranscript));

        await waitFor(() => expect(result.current.error).toContain("No speech detected"));
        expect(onTranscript).not.toHaveBeenCalled();
    });
});

describe("useInlineVoice persistence and structured results", () => {
    beforeEach(() => {
        vi.clearAllMocks();
        Object.assign(mocks.recorderState, {
            status: "idle",
            audio: null,
            elapsedMs: 0,
            error: "",
        });
    });

    it("passes structured metadata to onResult and persists independently", async () => {
        const save = vi.fn().mockResolvedValue(undefined);
        const onResult = vi.fn();
        mocks.transcribe.mockResolvedValue({
            text: "hello",
            provider: "test",
            model: "test",
            recording_id: "rec-1",
            transcript_id: "tr-1",
            language: "en",
        });
        mocks.recorderState.status = "recorded";
        mocks.recorderState.audio = new Blob(["audio"]);

        const { result } = renderHook(() => useInlineVoice(vi.fn(), undefined, { persistence: { save }, onResult }));

        await waitFor(() => expect(result.current.saveStatus).toBe("saved"));
        expect(onResult).toHaveBeenCalledWith(
            expect.objectContaining({
                text: "hello",
                recordingId: "rec-1",
                transcriptId: "tr-1",
                language: "en",
            }),
        );
        expect(save).toHaveBeenCalledTimes(1);
    });

    it("keeps a failed save retryable without retranscribing", async () => {
        const save = vi.fn().mockRejectedValueOnce(new Error("disk")).mockResolvedValueOnce(undefined);
        mocks.transcribe.mockResolvedValue({ text: "hello", provider: "test", model: "test" });
        mocks.recorderState.status = "recorded";
        mocks.recorderState.audio = new Blob(["audio"]);

        const { result } = renderHook(() => useInlineVoice(vi.fn(), undefined, { persistence: { save } }));

        await waitFor(() => expect(result.current.saveStatus).toBe("failed"));
        await act(async () => result.current.retrySave());
        expect(result.current.saveStatus).toBe("saved");
        expect(mocks.transcribe).toHaveBeenCalledTimes(1);
    });
});
