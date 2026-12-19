import { act, renderHook } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "@/lib/api";

const mocks = vi.hoisted(() => ({ transcribeAudio: vi.fn() }));
vi.mock("./api", async () => {
    const actual = await vi.importActual<typeof import("./api")>("./api");
    return { ...actual, transcribeAudio: mocks.transcribeAudio };
});

import { useTranscription } from "./useTranscription";

function apiError(status: number) {
    return new ApiError({ status, detail: "failed", fieldErrors: {} });
}

function waitForAbort(_audio: Blob, signal: AbortSignal): Promise<never> {
    return new Promise((_resolve, reject) => {
        signal.addEventListener("abort", () => reject(signal.reason));
    });
}

describe("useTranscription", () => {
    beforeEach(() => vi.clearAllMocks());

    it("publishes succeeded jobs", async () => {
        mocks.transcribeAudio.mockResolvedValue({ text: "hello", provider: "test", model: "test" });
        const { result } = renderHook(() => useTranscription());
        await act(async () => {
            await result.current.transcribe(new Blob(["a"]));
        });
        expect(result.current.job?.status).toBe("succeeded");
        expect(result.current.job?.result?.text).toBe("hello");
    });

    it("marks transient failures retryable and retries the same audio", async () => {
        const audio = new Blob(["a"]);
        mocks.transcribeAudio.mockRejectedValueOnce(apiError(503)).mockResolvedValueOnce({
            text: "recovered",
            provider: "test",
            model: "test",
        });
        const { result } = renderHook(() => useTranscription());
        await act(async () => {
            await expect(result.current.transcribe(audio)).rejects.toBeTruthy();
        });
        expect(result.current.canRetry).toBe(true);
        await act(async () => {
            await result.current.retry();
        });
        expect(result.current.job?.status).toBe("succeeded");
        expect(result.current.job?.attempt).toBe(2);
        expect(mocks.transcribeAudio.mock.calls[1][0]).toBe(audio);
    });

    it("does not retry permanent failures", async () => {
        mocks.transcribeAudio.mockRejectedValue(apiError(415));
        const { result } = renderHook(() => useTranscription());
        await act(async () => {
            await expect(result.current.transcribe(new Blob(["a"]))).rejects.toBeTruthy();
        });
        expect(result.current.job?.status).toBe("failed");
        expect(result.current.canRetry).toBe(false);
        await expect(result.current.retry()).rejects.toThrow("No retryable");
    });

    it("cancels an in-flight request", async () => {
        mocks.transcribeAudio.mockImplementation(waitForAbort);
        const { result } = renderHook(() => useTranscription());
        let pending: Promise<unknown> = Promise.resolve();
        act(() => {
            pending = result.current.transcribe(new Blob(["a"]));
        });
        act(() => result.current.cancel());
        await expect(pending).rejects.toBeTruthy();
        expect(result.current.job?.status).toBe("cancelled");
    });
});

describe("useTranscription guards", () => {
    it("rejects empty audio and resets state", async () => {
        const { result } = renderHook(() => useTranscription());
        await expect(result.current.transcribe(new Blob([]))).rejects.toThrow("Recording is empty");
        act(() => result.current.reset());
        expect(result.current.job).toBeNull();
        expect(result.current.isPending).toBe(false);
    });
});

describe("transcription timeouts", () => {
    it("keeps timed out audio available for explicit retry", async () => {
        vi.useFakeTimers();
        const audio = new Blob(["a"]);
        mocks.transcribeAudio
            .mockImplementationOnce(waitForAbort)
            .mockResolvedValueOnce({ text: "recovered", provider: "test", model: "test" });
        const { result, unmount } = renderHook(() => useTranscription({ timeoutMs: 10 }));
        try {
            await act(async () => {
                const pending = expect(result.current.transcribe(audio)).rejects.toThrow("timed out");
                await vi.advanceTimersByTimeAsync(10);
                await pending;
            });
            expect(result.current.canRetry).toBe(true);
            await act(async () => {
                await result.current.retry();
            });
            expect(result.current.job?.status).toBe("succeeded");
        } finally {
            unmount();
            vi.useRealTimers();
        }
    });
});
