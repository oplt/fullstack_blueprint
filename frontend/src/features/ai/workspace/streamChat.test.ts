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
        await expect(streamChat("Hello", onText, new AbortController().signal)).resolves.toBe("Hello");
        expect(onText.mock.calls).toEqual([["Hi"], ["Hello"]]);
    });
    it("rejects a truncated stream", async () => {
        mock.mockResolvedValue(response([{ ...base, sequence: 1, type: "text.delta", delta: "Hi" }]));
        await expect(streamChat("Hello", vi.fn(), new AbortController().signal)).rejects.toThrow("before completion");
    });
});
