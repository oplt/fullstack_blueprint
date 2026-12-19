import { describe, expect, it, vi } from "vitest";
import { createEventBuffer } from "./eventBuffer";

describe("frontend event buffer", () => {
    it("batches events and stops retrying after sustained failures", async () => {
        const send = vi.fn(async (events: string[]) => events.length < 0);
        const buffer = createEventBuffer(send);
        buffer.track("one");
        buffer.track("two");
        for (let attempt = 0; attempt < 6; attempt += 1) await buffer.flush();
        expect(send).toHaveBeenCalledTimes(5);
        expect(send.mock.calls[0]?.[0]).toEqual(["one", "two"]);
        buffer.dispose();
    });
});
