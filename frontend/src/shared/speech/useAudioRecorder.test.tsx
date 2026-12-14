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

    it("summarizes a two-hour checkpoint journal without loading every blob at once", async () => {
        const total = 2 * 60 * 60;
        let visited = 0;
        const transactions: Array<{ oncomplete: () => void }> = [];
        const database = {
            close: vi.fn(),
            transaction: () => {
                const transaction = {
                    oncomplete: () => undefined,
                    objectStore: () => ({
                        index: (name: string) => ({
                            openCursor: () => {
                                const request = {
                                    result: null as null | { value: unknown; continue: () => void },
                                    onsuccess: () => undefined,
                                };
                                let index = 0;
                                const advance = () => {
                                    request.result =
                                        name === "scope" && index < total
                                            ? {
                                                  value: {
                                                      id: "capture",
                                                      sequence: index,
                                                      blob: new Blob(["x"]),
                                                      elapsedMs: index * 1_000,
                                                      createdAt: 1,
                                                      expiresAt: Date.now() + 60_000,
                                                  },
                                                  continue: () => {
                                                      index += 1;
                                                      visited += 1;
                                                      queueMicrotask(advance);
                                                  },
                                              }
                                            : null;
                                    request.onsuccess();
                                    if (!request.result) queueMicrotask(() => transaction.oncomplete());
                                };
                                queueMicrotask(advance);
                                return request;
                            },
                        }),
                        getAll: () => {
                            throw new Error("Bulk checkpoint load is not allowed");
                        },
                    }),
                };
                transactions.push(transaction);
                return transaction;
            },
        };
        vi.stubGlobal("indexedDB", {
            open: () => {
                const request = { result: database, onsuccess: () => undefined };
                queueMicrotask(() => request.onsuccess());
                return request;
            },
        });
        vi.stubGlobal("IDBKeyRange", { upperBound: vi.fn(), only: vi.fn() });
        const { result } = renderHook(() => useAudioRecorder(undefined, { recoveryScope: "user:meeting" }));

        const recoveries = await result.current.listRecoveries();

        expect(visited).toBe(total);
        expect(recoveries[0]).toMatchObject({ bytes: total, elapsedMs: (total - 1) * 1_000 });
        expect(transactions).toHaveLength(2);
    });

    it("stops incremental capture when local checkpoint storage fails", async () => {
        const { handlers, recorder } = harness();
        vi.stubGlobal("indexedDB", {
            open: () => {
                const request = { error: new Error("Quota exceeded"), onerror: () => undefined };
                queueMicrotask(() => request.onerror());
                return request;
            },
        });
        const onChunk = vi.fn();
        const { result } = renderHook(() => useAudioRecorder(undefined, { recoveryScope: "user:meeting", onChunk }));
        result.current.waveformRef.current = document.createElement("div");
        await act(async () => result.current.start());

        act(() => handlers.get("record-data-available")?.(new Blob(["audio"])));

        await waitFor(() => expect(recorder.stopRecording).toHaveBeenCalledOnce());
        expect(onChunk).toHaveBeenCalledOnce();
        expect(result.current.recoveryError).toContain("Keep this tab open");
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
