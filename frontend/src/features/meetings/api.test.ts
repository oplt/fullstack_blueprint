import { expect, it, vi } from "vitest";

import { apiFetch } from "@/lib/api";

import { deleteMeeting, uploadMeetingSegments } from "./api";

vi.mock("@/lib/api", () => ({ apiFetch: vi.fn() }));

it("deletes a meeting through the authenticated API", async () => {
    await deleteMeeting("meeting/id");

    expect(apiFetch).toHaveBeenCalledWith("/meetings/meeting%2Fid", { method: "DELETE" });
});

it("sends existing audio fragments in sequence as one multipart request", async () => {
    const chunks = [
        { blob: new Blob(["first"], { type: "audio/webm" }), sequence: 4 },
        { blob: new Blob(["second"], { type: "audio/webm" }), sequence: 5 },
    ];
    await uploadMeetingSegments("recording", chunks);

    expect(apiFetch).toHaveBeenCalledOnce();
    const [path, options] = vi.mocked(apiFetch).mock.calls[0];
    if (!options) throw new Error("Missing upload options");
    expect(path).toBe("/speech/recordings/recording/segments/batch");
    expect(options.method).toBe("POST");
    expect(options.body).toBeInstanceOf(FormData);
    const form = options.body as FormData;
    expect(form.get("start_sequence")).toBe("4");
    expect(form.getAll("files").map((file) => (file as File).size)).toEqual([5, 6]);
    expect(form.getAll("files").map((file) => (file as File).name)).toEqual([
        "meeting-segment-4.webm",
        "meeting-segment-5.webm",
    ]);
});
