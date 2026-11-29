import { beforeEach, describe, expect, it, vi } from "vitest";
import { z } from "zod";
import { ApiError, apiFetch } from "@/lib/api";
import { isAbortError, isRetryableTranscriptionError, transcribeAudio, transcriptionErrorMessage } from "./api.ts";

vi.mock("@/lib/api", async () => {
    const actual = await vi.importActual<typeof import("@/lib/api")>("@/lib/api");
    return { ...actual, apiFetch: vi.fn() };
});
const mock = vi.mocked(apiFetch);

describe("speech api helpers", () => {
    beforeEach(() => mock.mockReset());

    it("classifies abort and retryable errors", () => {
        expect(isAbortError({ name: "AbortError" })).toBe(true);
        expect(isAbortError(null)).toBe(false);
        expect(isRetryableTranscriptionError(new DOMException("x", "AbortError"))).toBe(false);
        expect(isRetryableTranscriptionError(new z.ZodError([]))).toBe(false);
        expect(isRetryableTranscriptionError(new SyntaxError("bad"))).toBe(false);
        expect(isRetryableTranscriptionError(new ApiError({ status: 429, detail: "x", fieldErrors: {} }))).toBe(true);
        expect(isRetryableTranscriptionError(new ApiError({ status: 503, detail: "x", fieldErrors: {} }))).toBe(true);
        expect(isRetryableTranscriptionError(new ApiError({ status: 422, detail: "x", fieldErrors: {} }))).toBe(false);
        expect(isRetryableTranscriptionError(new TypeError("network"))).toBe(true);
        expect(isRetryableTranscriptionError(new Error("other"))).toBe(false);
    });

    it("maps errors to localized messages", () => {
        const t = (key: string) => key;
        expect(transcriptionErrorMessage(new z.ZodError([]), t)).toBe("speech.errors.invalidResponse");
        expect(transcriptionErrorMessage(new SyntaxError("bad"), t)).toBe("speech.errors.invalidResponse");
        expect(transcriptionErrorMessage(new DOMException("x", "AbortError"), t)).toBe("speech.errors.cancelled");
        expect(transcriptionErrorMessage(new ApiError({ status: 401, detail: "x", fieldErrors: {} }), t)).toBe(
            "speech.errors.sessionExpired",
        );
        expect(transcriptionErrorMessage(new Error("other"))).toBe(
            "Could not transcribe the recording. Please try again.",
        );
    });

    it("uploads the correct extension and parses the response", async () => {
        mock.mockResolvedValue({ text: "hello", provider: "test", model: "test" });
        const result = await transcribeAudio(new Blob(["abc"], { type: "audio/mp4" }));
        expect(mock.mock.calls[0]?.[0]).toBe("/speech/transcriptions");
        expect(result.text).toBe("hello");
        const body = mock.mock.calls[0]?.[1]?.body;
        expect(body).toBeInstanceOf(FormData);
        const file = (body as FormData).get("file") as File;
        expect(file.name).toBe("recording.m4a");
    });

    it("rejects empty audio before calling the backend", async () => {
        await expect(transcribeAudio(new Blob([]))).rejects.toMatchObject({ status: 422 });
        expect(mock).not.toHaveBeenCalled();
    });
});

describe("speech persistence options", () => {
    beforeEach(() => mock.mockReset());

    it("sends persistence, policy and idempotency metadata", async () => {
        mock.mockResolvedValue({
            text: "hello",
            provider: "test",
            model: "test",
            recording_id: "rec-1",
            transcript_id: "tr-1",
        });
        await transcribeAudio(new Blob(["abc"], { type: "audio/webm" }), undefined, {
            mode: "chat",
            persistAudio: false,
            persistTranscript: true,
            processingPolicy: "local_only",
            idempotencyKey: "stable-key",
        });
        const init = mock.mock.calls[0]?.[1];
        const body = init?.body as FormData;
        expect(body.get("persist_audio")).toBe("false");
        expect(body.get("mode")).toBe("chat");
        expect(body.get("persist_transcript")).toBe("true");
        expect(body.get("processing_policy")).toBe("local_only");
        expect(init?.headers).toEqual({ "Idempotency-Key": "stable-key" });
    });
});

describe("speech persistence defaults", () => {
    beforeEach(() => mock.mockReset());

    it("omits idempotency headers when no key is provided", async () => {
        mock.mockResolvedValue({ text: "hello", provider: "test", model: "test" });
        await transcribeAudio(new Blob(["abc"], { type: "audio/ogg" }), undefined, {
            persistAudio: true,
        });
        const init = mock.mock.calls[0]?.[1];
        const body = init?.body as FormData;
        expect(body.get("persist_audio")).toBe("true");
        expect(body.get("persist_transcript")).toBeNull();
        expect(init?.headers).toBeUndefined();
    });
});
