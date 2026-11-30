import { beforeEach, describe, expect, it, vi } from "vitest";
import { apiFetchStream } from "@/lib/api";
import { streamChat } from "./streamChat.ts";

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
    it("rejects a truncated stream", async () => {
        mock.mockResolvedValue(response([{ ...base, sequence: 1, type: "text.delta", delta: "Hi" }]));
        await expect(streamChat("Hello", vi.fn(), new AbortController().signal)).rejects.toThrow("before completion");
    });
});

describe("structured conversation transport", () => {
    beforeEach(() => mock.mockReset());

    it("sends explicit MCP execution mode for a selected connection", async () => {
        mock.mockResolvedValue(
            response([{ ...base, sequence: 1, type: "run.completed", response: { output_text: "done" } }]),
        );
        await streamChat("find issues", vi.fn(), new AbortController().signal, { mcpConnectionId: "selected" });
        const body = JSON.parse(String(mock.mock.calls[0]?.[1]?.body));
        expect(body.assistant_mode).toBe("mcp");
        expect(body.mcp_connection_id).toBe("selected");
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
        expect(body.retrieval_mode).toBe("auto");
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
