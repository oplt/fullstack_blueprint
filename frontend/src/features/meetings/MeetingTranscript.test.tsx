import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "@/lib/api";

import { MeetingTranscript } from "./MeetingTranscript";
import type { MeetingTranscript as Transcript } from "./types";

const mocks = vi.hoisted(() => ({
    data: null as Transcript | null,
    revise: vi.fn(),
    createUrl: vi.fn<(blob: Blob) => string>().mockReturnValue("blob:transcript"),
    revokeUrl: vi.fn(),
}));

vi.mock("./useMeetingDetail", () => ({
    useMeetingTranscript: () => ({ data: mocks.data, isPending: false, isError: false }),
}));
vi.mock("./api", () => ({ reviseMeetingTranscript: mocks.revise }));

function renderTranscript() {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    return render(
        <QueryClientProvider client={client}>
            <MemoryRouter>
                <MeetingTranscript meetingId="meeting-1" />
            </MemoryRouter>
        </QueryClientProvider>,
    );
}

describe("meeting transcript", () => {
    beforeEach(() => {
        vi.clearAllMocks();
        mocks.data = {
            meeting_id: "meeting-1",
            recording_id: "recording-1",
            transcript_id: "transcript-2",
            transcript_version: 2,
            edited_transcript_id: null,
            text: "Corrected text",
            canonical_text: "Corrected text",
            raw_text: "Grüße\n世界",
            raw_version: 1,
            corrected: true,
            segments: [{ id: "segment-1", start_ms: 0, end_ms: 1000, text: "Corrected text" }],
        };
        vi.stubGlobal(
            "URL",
            Object.assign(URL, {
                createObjectURL: mocks.createUrl,
                revokeObjectURL: mocks.revokeUrl,
            }),
        );
    });

    it("exports the retained original UTF-8 text separately from the corrected version", async () => {
        const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);
        renderTranscript();
        fireEvent.click(screen.getByRole("button", { name: "Download raw transcript" }));
        expect(click).toHaveBeenCalledOnce();
        const blob = mocks.createUrl.mock.calls[0]?.[0] as Blob;
        const text = await new Promise<string>((resolve) => {
            const reader = new FileReader();
            reader.onload = () => resolve(String(reader.result));
            reader.readAsText(blob);
        });
        expect(text).toBe("Grüße\n世界");
        expect(blob.type).toBe("text/plain;charset=utf-8");
        expect(screen.getByRole("button", { name: "Download corrected transcript" })).toBeVisible();
        click.mockRestore();
    });
    it("labels a machine reprocess as current transcript, not a human correction", () => {
        mocks.data = { ...mocks.data!, corrected: false };
        renderTranscript();
        expect(screen.getByRole("button", { name: "Download current transcript" })).toBeVisible();
        expect(screen.queryByRole("button", { name: "Download corrected transcript" })).not.toBeInTheDocument();
    });
    it("labels the canonical text when no original STT revision is retained", () => {
        mocks.data = { ...mocks.data!, raw_text: null, raw_version: null };
        renderTranscript();
        expect(screen.getByRole("button", { name: "Download canonical transcript" })).toBeVisible();
        expect(screen.queryByRole("button", { name: "Download raw transcript" })).not.toBeInTheDocument();
    });

    it("submits the version and segments captured when editing began", async () => {
        mocks.revise.mockResolvedValue({ transcript_id: "new", transcript_version: 4 });
        const view = renderTranscript();
        fireEvent.click(screen.getByRole("button", { name: "Correct transcript" }));
        fireEvent.change(screen.getByRole("textbox"), { target: { value: "My draft" } });
        mocks.data = {
            ...mocks.data!,
            transcript_version: 3,
            segments: [{ id: "segment-1", start_ms: 0, end_ms: 1000, text: "Other edit" }],
        };
        view.rerender(
            <QueryClientProvider client={new QueryClient()}>
                <MemoryRouter>
                    <MeetingTranscript meetingId="meeting-1" />
                </MemoryRouter>
            </QueryClientProvider>,
        );
        fireEvent.click(screen.getByRole("button", { name: "Publish correction" }));
        await waitFor(() =>
            expect(mocks.revise).toHaveBeenCalledWith("meeting-1", {
                expected_transcript_version: 2,
                segments: [{ id: "segment-1", start_ms: 0, end_ms: 1000, text: "My draft", speaker_id: null }],
            }),
        );
    });
    it("keeps text export available when timestamped segments are missing", () => {
        mocks.data = { ...mocks.data!, segments: [] };
        renderTranscript();
        expect(screen.getByRole("button", { name: "Download raw transcript" })).toBeVisible();
        expect(screen.queryByRole("button", { name: "Correct transcript" })).not.toBeInTheDocument();
    });
    it("keeps a stale draft after a version conflict for explicit review", async () => {
        mocks.revise.mockRejectedValueOnce(new ApiError({ status: 409, detail: "Conflict", fieldErrors: {} }));
        renderTranscript();
        fireEvent.click(screen.getByRole("button", { name: "Correct transcript" }));
        fireEvent.change(screen.getByRole("textbox"), { target: { value: "My draft" } });
        fireEvent.click(screen.getByRole("button", { name: "Publish correction" }));
        await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("changed while you were editing"));
        expect(screen.getByRole("textbox")).toHaveValue("My draft");
        expect(screen.getByRole("button", { name: "Cancel" })).toBeVisible();
        expect(screen.getByRole("button", { name: "Publish correction" })).toBeDisabled();
    });
});
