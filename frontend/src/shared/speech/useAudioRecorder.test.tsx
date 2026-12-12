import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
    createWave: vi.fn(),
    createRecord: vi.fn(),
}));

vi.mock("wavesurfer.js", () => ({ default: { create: mocks.createWave } }));
vi.mock("wavesurfer.js/dist/plugins/record.esm.js", () => ({
    default: { create: mocks.createRecord },
}));

import { useAudioRecorder } from "./useAudioRecorder";

type Handler = (value: unknown) => void;

function harness() {
    const handlers = new Map<string, Handler>();
    const track = {
        stop: vi.fn(),
        addEventListener: vi.fn(),
        removeEventListener: vi.fn(),
    };
    const stream = {
        getTracks: () => [track],
        getAudioTracks: () => [track],
    };
    const recorder = {
        on: vi.fn((event: string, handler: Handler) => {
            handlers.set(event, handler);
            return () => handlers.delete(event);
        }),
        startMic: vi.fn(async () => stream),
        startRecording: vi.fn(async () => undefined),
        stopRecording: vi.fn(),
        stopMic: vi.fn(),
        isRecording: vi.fn(() => true),
        isPaused: vi.fn(() => false),
        pauseRecording: vi.fn(),
        resumeRecording: vi.fn(),
    };
    const wave = {
        registerPlugin: vi.fn(() => recorder),
        destroy: vi.fn(),
    };
    mocks.createWave.mockReturnValue(wave);
    mocks.createRecord.mockReturnValue({});
    return { handlers, track, recorder, wave };
}

async function mountRecorder() {
    const result = renderHook(() => useAudioRecorder());
    const container = document.createElement("div");
    result.result.current.waveformRef.current = container;
    return result;
}

describe("useAudioRecorder", () => {
    afterEach(() => vi.unstubAllGlobals());
    beforeEach(() => {
        vi.clearAllMocks();
    });

    it("releases the microphone when cancelled while permission is pending", async () => {
        const { track, recorder, wave } = harness();
        let resolveMic: ((value: unknown) => void) | null = null;
        recorder.startMic.mockImplementation(
            () =>
                new Promise((resolve) => {
                    resolveMic = resolve as unknown as (value: unknown) => void;
                }),
        );
        const { result } = await mountRecorder();

        act(() => {
            void result.current.start();
        });
        await waitFor(() => expect(recorder.startMic).toHaveBeenCalled());

        act(() => result.current.reset());
        await act(async () => {
            resolveMic?.({
                getTracks: () => [track],
                getAudioTracks: () => [track],
            });
        });

        expect(track.stop).toHaveBeenCalled();
        expect(wave.destroy).toHaveBeenCalled();
    });

    it("stops the microphone and waveform exactly once on unmount", async () => {
        const { recorder, wave } = harness();
        const { result, unmount } = await mountRecorder();

        await act(async () => {
            await result.current.start();
        });
        expect(result.current.status).toBe("recording");

        unmount();

        expect(recorder.stopMic).toHaveBeenCalledTimes(1);
        expect(wave.destroy).toHaveBeenCalledTimes(1);
    });

    it("stops recording only once when stop is called repeatedly", async () => {
        const { recorder } = harness();
        const { result } = await mountRecorder();
        await act(async () => {
            await result.current.start();
        });

        act(() => {
            result.current.stop();
            result.current.stop();
        });

        expect(recorder.stopRecording).toHaveBeenCalledTimes(1);
    });

    it("reports a disconnected microphone as a recoverable error", async () => {
        const { track } = harness();
        const { result } = await mountRecorder();
        await act(async () => {
            await result.current.start();
        });

        const onEnded = track.addEventListener.mock.calls.find(([event]) => event === "ended")?.[1] as
            (() => void) | undefined;
        act(() => onEnded?.());

        expect(result.current.status).toBe("error");
        expect(result.current.error).toContain("Microphone disconnected");
        expect(track.removeEventListener).toHaveBeenCalledWith("ended", onEnded);
    });

    it("pauses and resumes recording", async () => {
        const { recorder } = harness();
        const { result } = await mountRecorder();
        await act(async () => {
            await result.current.start();
        });

        recorder.isPaused.mockReturnValue(true);
        act(() => result.current.pause());
        expect(recorder.pauseRecording).toHaveBeenCalledTimes(1);
        expect(result.current.status).toBe("paused");

        act(() => result.current.resume());
        expect(recorder.resumeRecording).toHaveBeenCalledTimes(1);
        expect(result.current.status).toBe("recording");
    });

    it("keeps one capture key through recording and clears it on discard", async () => {
        const { handlers } = harness();
        const { result } = await mountRecorder();
        await act(async () => result.current.start());
        const captureId = result.current.captureId;
        expect(captureId).toBeTruthy();

        act(() => handlers.get("record-end")?.(new Blob(["audio"])));
        expect(result.current.captureId).toBe(captureId);
        expect(result.current.status).toBe("recorded");

        act(() => result.current.reset());
        expect(result.current.captureId).toBeUndefined();
    });

    it("fails a stop that never receives record-end after the watchdog", async () => {
        const { recorder } = harness();
        const { result } = await mountRecorder();
        await act(async () => {
            await result.current.start();
        });

        vi.useFakeTimers();
        act(() => result.current.stop());
        expect(result.current.status).toBe("stopping");
        act(() => vi.advanceTimersByTime(5_000));
        vi.useRealTimers();

        expect(result.current.status).toBe("error");
        expect(result.current.error).toContain("could not be finalized");
        expect(recorder.stopMic).toHaveBeenCalled();
    });

    it("destroys the waveform when plugin registration fails", async () => {
        const { wave } = harness();
        mocks.createWave.mockReturnValue(wave);
        wave.registerPlugin.mockImplementation(() => {
            throw new Error("plugin failure");
        });
        const { result } = await mountRecorder();

        await act(async () => {
            await result.current.start();
        });

        expect(wave.destroy).toHaveBeenCalledTimes(1);
        expect(result.current.status).toBe("error");
    });
    it.each([
        { sequences: [0, 1], final: true, totalBytes: 4, expired: false, complete: true },
        { sequences: [0, 1], final: false, totalBytes: 4, expired: false, complete: false },
        { sequences: [0, 2], final: true, totalBytes: 4, expired: false, complete: false },
        { sequences: [0, 1], final: true, totalBytes: 6, expired: false, complete: false },
        { sequences: [0, 1], final: true, totalBytes: 4, expired: true, complete: false },
        { sequences: [], final: true, totalBytes: undefined, legacyBlob: "abcd", expired: false, complete: false },
        { sequences: [], final: true, totalBytes: undefined, legacyBlob: "", expired: false, complete: false },
    ])(
        "requires complete native recovery checkpoints: %j",
        async ({ sequences, final, totalBytes, expired, complete, legacyBlob = "" }) => {
            const entries = sequences.map((sequence) => ({
                sequence,
                blob: new Blob(["ab"]),
                expiresAt: Date.now() + 60_000,
                totalBytes,
            }));
            if (final)
                entries.push({
                    sequence: -1,
                    blob: new Blob([legacyBlob]),
                    totalBytes,
                    expiresAt: expired ? 0 : Date.now() + 60_000,
                });
            const transaction = {
                oncomplete: () => undefined,
                objectStore: () => ({
                    getAll: () => {
                        queueMicrotask(() => transaction.oncomplete());
                        return { result: entries };
                    },
                }),
            };
            const database = { transaction: () => transaction, close: vi.fn() };
            vi.stubGlobal("indexedDB", {
                open: () => {
                    const request = { result: database, onsuccess: () => undefined };
                    queueMicrotask(() => request.onsuccess());
                    return request;
                },
            });
            vi.stubGlobal("IDBKeyRange", { bound: vi.fn() });
            const { result } = renderHook(() => useAudioRecorder(undefined, { recoveryScope: "user:meeting" }));
            const upload = await result.current.recoveryUpload("capture");
            expect(upload.complete).toBe(complete);
            expect(upload.chunks.map((chunk) => chunk.sequence)).toEqual(sequences);
        },
    );
});
