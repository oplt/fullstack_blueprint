import { beforeEach, describe, expect, it, vi } from "vitest";
import { apiFetchStream } from "@/lib/api";
import { buildAssistantCommand, streamChat } from "./streamChat.ts";

vi.mock("@/lib/api", () => ({ apiFetchStream: vi.fn() }));
const mock = vi.mocked(apiFetchStream);
function response(events: object[]) {
    return new Response(events.map((event) => `data: ${JSON.stringify(event)}\n\n`).join(""), {
        headers: { "Content-Type": "text/event-stream" },
    });
}
const base = { run_id: "run-1" };
describe("streamChat backend wire adapter", () => {
    beforeEach(() => mock.mockReset());
    it("streams dotted events and uses canonical final output", async () => {
        mock.mockResolvedValue(
            response([
                { ...base, sequence: 1, type: "run.started" },
                { ...base, sequence: 2, type: "text.delta", delta: "Hi" },
                { ...base, sequence: 2, type: "text.delta", delta: "Hi" },
                { ...base, sequence: 3, type: "run.completed", response: { output_text: "Hello" } },
            ]),
        );
        const onText = vi.fn();
        await expect(streamChat("Hello", onText, new AbortController().signal)).resolves.toMatchObject({
            content: "Hello",
        });
        expect(onText.mock.calls).toEqual([["Hi"], ["Hello"]]);
    });
    it("counts Unicode code points at the server prompt limit", async () => {
        mock.mockResolvedValue(
            response([{ ...base, sequence: 1, type: "run.completed", response: { output_text: "ok" } }]),
        );
        const input = "😀".repeat(32_000);
        const signal = new AbortController().signal;
        await expect(streamChat(input, vi.fn(), signal)).resolves.toMatchObject({ content: "ok" });
        await expect(streamChat(input + "a", vi.fn(), signal)).rejects.toThrow("prompt length");
        expect(mock).toHaveBeenCalledOnce();
    });
    it("rejects a truncated stream", async () => {
        mock.mockResolvedValue(response([{ ...base, sequence: 1, type: "text.delta", delta: "Hi" }]));
        await expect(streamChat("Hello", vi.fn(), new AbortController().signal)).rejects.toThrow("before completion");
    });
    it("surfaces structured run.failed reason without leaking remote detail", async () => {
        mock.mockResolvedValue(
            response([
                {
                    ...base,
                    sequence: 1,
                    type: "run.failed",
                    error_type: "authentication",
                    error_reason: "auth_required",
                    message: "Reconnect to authorize this MCP account",
                },
            ]),
        );
        await expect(streamChat("Hello", vi.fn(), new AbortController().signal)).rejects.toThrow(
            "Reconnect to authorize this MCP account",
        );
    });
    it("surfaces run.failed without error_reason", async () => {
        mock.mockResolvedValue(
            response([
                {
                    ...base,
                    sequence: 1,
                    type: "run.failed",
                    error_type: "provider",
                    message: "AI provider execution failed",
                },
            ]),
        );
        await expect(streamChat("Hello", vi.fn(), new AbortController().signal)).rejects.toThrow(
            "AI provider execution failed",
        );
    });
});

describe("structured conversation transport", () => {
    beforeEach(() => mock.mockReset());

    it("sends an explicitly selected account and reports automatic discovery failure", async () => {
        mock.mockResolvedValue(
            response([
                {
                    ...base,
                    sequence: 1,
                    type: "external.degraded",
                    message: "External tools are temporarily unavailable.",
                },
                { ...base, sequence: 2, type: "run.completed", response: { output_text: "done" } },
            ]),
        );
        const progress = vi.fn();
        await streamChat("search", vi.fn(), new AbortController().signal, { mcpConnectionId: "connection" }, progress);
        const body = JSON.parse(String(mock.mock.calls[0]?.[1]?.body));
        expect(body.mcp_connection_id).toBe("connection");
        expect(progress).toHaveBeenCalledWith(
            expect.objectContaining({
                id: "external.degraded",
                status: "failed",
            }),
        );
    });

    it("never sends manual assistant mode or retrieval mode fields", async () => {
        mock.mockResolvedValue(
            response([{ ...base, sequence: 1, type: "run.completed", response: { output_text: "done" } }]),
        );
        await streamChat("find issues", vi.fn(), new AbortController().signal, {
            pageContext: { module: "projects", includePageContext: true },
        });
        const body = JSON.parse(String(mock.mock.calls[0]?.[1]?.body));
        expect(body).not.toHaveProperty("assistant_mode");
        expect(body).not.toHaveProperty("intent_mode");
        expect(body).not.toHaveProperty("retrieval_mode");
        expect(body).not.toHaveProperty("mcp_connection_id");
        expect(body.client_request_id).toEqual(expect.any(String));
        expect(body.source).toBe("text");
    });

    it("sends structured history, voice source and conversation id", async () => {
        mock.mockResolvedValue(
            new Response(
                [
                    `data: ${JSON.stringify({ ...base, sequence: 1, type: "text.delta", delta: "Hi" })}\n\n`,
                    `data: ${JSON.stringify({ ...base, sequence: 2, type: "run.completed", response: { output_text: "Hello" } })}\n\n`,
                ].join(""),
                {
                    headers: {
                        "Content-Type": "text/event-stream",
                        "x-ai-conversation-id": "conv-1",
                    },
                },
            ),
        );

        const result = await streamChat("Hello", vi.fn(), new AbortController().signal, {
            conversationId: "conv-0",
            voiceSource: { recordingId: "rec-1", transcriptId: "tr-1" },
            history: [
                { role: "user", content: "Earlier", voiceSource: { recordingId: "rec-2", transcriptId: "tr-2" } },
                { role: "assistant", content: "Answer" },
            ],
        });

        expect(result).toMatchObject({ content: "Hello", conversationId: "conv-1", citations: [] });
        const body = JSON.parse(String(mock.mock.calls[0]?.[1]?.body));
        expect(body.conversation_id).toBe("conv-0");
        expect(body.voice_source).toEqual({ recording_id: "rec-1", transcript_id: "tr-1" });
        expect(body.history).toEqual([
            {
                role: "user",
                content: "Earlier",
                voice_sources: [{ recording_id: "rec-2", transcript_id: "tr-2" }],
            },
            { role: "assistant", content: "Answer" },
        ]);
        expect(body.user_prompt).toBe("Hello");
        expect(body.source).toBe("voice");
        expect(body).not.toHaveProperty("retrieval_mode");
    });

    it("bounds history and rejects invalid prompts", async () => {
        await expect(streamChat("   ", vi.fn(), new AbortController().signal)).rejects.toThrow(
            "Invalid AI prompt length",
        );
    });
});

describe("assistant sources", () => {
    beforeEach(() => mock.mockReset());

    it("collects source metadata and forwards page context", async () => {
        mock.mockResolvedValue(
            response([
                {
                    ...base,
                    sequence: 0,
                    type: "sources",
                    sources: [
                        {
                            id: "chunk-1",
                            title: "requirements.pdf",
                            snippet: "Authentication uses sessions",
                            sourceType: "document",
                        },
                    ],
                },
                { ...base, sequence: 1, type: "text.delta", delta: "Answer" },
                { ...base, sequence: 2, type: "run.completed", response: { output_text: "Answer" } },
            ]),
        );
        const result = await streamChat("What do the docs say?", vi.fn(), new AbortController().signal, {
            pageContext: {
                module: "projects",
                projectId: "project-1",
                includePageContext: true,
            },
        });
        expect(result.citations).toEqual([
            {
                id: "chunk-1",
                title: "requirements.pdf",
                snippet: "Authentication uses sessions",
                sourceType: "document",
            },
        ]);
        const body = JSON.parse(String(mock.mock.calls[0]?.[1]?.body));
        expect(body.page_context.project_id).toBe("project-1");
        expect(body.page_context.include_page_context).toBe(true);
    });
});

describe("assistant tool progress", () => {
    beforeEach(() => mock.mockReset());

    it("forwards sanitized tool progress events", async () => {
        mock.mockResolvedValue(
            response([
                { ...base, sequence: 1, type: "tool.started", tool_identifier: "rag.search", message: "Running" },
                { ...base, sequence: 2, type: "tool.completed", tool_identifier: "rag.search" },
                { ...base, sequence: 3, type: "run.completed", response: { output_text: "done" } },
            ]),
        );
        const progress: { toolIdentifier: string; status: string }[] = [];
        await streamChat("find docs", vi.fn(), new AbortController().signal, undefined, (item) =>
            progress.push({ toolIdentifier: item.toolIdentifier, status: item.status }),
        );
        expect(progress).toEqual([
            { toolIdentifier: "rag.search", status: "running" },
            { toolIdentifier: "rag.search", status: "completed" },
        ]);
    });
});

describe("assistant approvals", () => {
    beforeEach(() => mock.mockReset());

    it("returns a persisted pending approval instead of claiming success", async () => {
        mock.mockResolvedValue(
            response([
                { ...base, sequence: 1, type: "run.started" },
                {
                    ...base,
                    sequence: 2,
                    type: "approval.required",
                    approval_id: "approval-1",
                    reason: "projects.create_task requires approval",
                },
                { ...base, sequence: 3, type: "text.delta", delta: "Approval required." },
                {
                    ...base,
                    sequence: 4,
                    type: "run.completed",
                    response: { output_text: "Approval required." },
                },
            ]),
        );
        const result = await streamChat("Create a task", vi.fn(), new AbortController().signal);
        expect(result.approval).toEqual({
            runId: "run-1",
            approvalId: "approval-1",
            reason: "projects.create_task requires approval",
        });
        expect(result.runId).toBe("run-1");
    });
});

describe("canonical assistant command", () => {
    it("uses one contract for text and voice input", () => {
        const text = buildAssistantCommand("hello", {}, "request-1");
        expect(text.input).toEqual({ text: "hello", source: "text" });
        expect(text.requestId).toBe("request-1");

        const voice = buildAssistantCommand("summarize this", {
            voiceSource: { recordingId: "rec-1", transcriptId: "tr-1" },
        });
        expect(voice.input).toMatchObject({
            source: "voice",
            recordingId: "rec-1",
            transcriptId: "tr-1",
        });
    });
});

describe("voice provenance normalization", () => {
    it("recognizes plural-only voice input and retains every source", async () => {
        mock.mockReset();
        mock.mockResolvedValue(
            response([{ ...base, sequence: 1, type: "run.completed", response: { output_text: "done" } }]),
        );
        await streamChat("Create tasks", vi.fn(), new AbortController().signal, {
            voiceSources: [
                { recordingId: "rec-1", transcriptId: "tr-1" },
                { recordingId: "rec-2", transcriptId: "tr-2" },
            ],
        });
        const body = JSON.parse(String(mock.mock.calls[0]?.[1]?.body));
        expect(body.source).toBe("voice");
        expect(body.voice_sources).toEqual([
            { recording_id: "rec-1", transcript_id: "tr-1" },
            { recording_id: "rec-2", transcript_id: "tr-2" },
        ]);
    });
});
