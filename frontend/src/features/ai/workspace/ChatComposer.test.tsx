import { useState } from "react";
import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

const speechMock = vi.hoisted(() => {
    const state = {
        waveformRef: { current: null as HTMLDivElement | null },
        status: "idle" as string,
        elapsedMs: 0,
        error: "",
        canRetry: false,
        start: vi.fn(),
        stop: vi.fn(),
        togglePause: vi.fn(),
        cancel: vi.fn(),
        retry: vi.fn(),
    };
    return { state, onTranscript: null as ((text: string) => void) | null };
});

vi.mock("@/shared/speech/useInlineVoice", () => ({
    useInlineVoice: (callback: (text: string) => void) => {
        speechMock.onTranscript = callback;
        return speechMock.state;
    },
}));

import { ChatComposer } from "./ChatComposer";

const MAX_PROMPT = 32_000;

function Harness({ initialValue, onChange }: { initialValue: string; onChange: (value: string) => void }) {
    const [value, setValue] = useState(initialValue);
    return (
        <ChatComposer
            value={value}
            onChange={(next) => {
                setValue(next);
                onChange(next);
            }}
            onSend={vi.fn()}
            onStop={vi.fn()}
            generating={false}
            speechEnabled
        />
    );
}

describe("ChatComposer transcript review", () => {
    beforeEach(() => {
        speechMock.onTranscript = null;
    });

    it("preserves an over-limit transcript instead of truncating it", async () => {
        const onChange = vi.fn();
        const initial = "x".repeat(MAX_PROMPT - 5);
        render(<Harness initialValue={initial} onChange={onChange} />);

        act(() => speechMock.onTranscript?.("a long transcript"));

        const editor = screen.getByLabelText("Edit transcription") as HTMLTextAreaElement;
        expect(editor.value).toBe("a long transcript");
        expect((screen.getByLabelText("AI message") as HTMLTextAreaElement).value).toHaveLength(initial.length);
    });

    it("blocks insertion when the prompt limit would be exceeded", async () => {
        const user = userEvent.setup();
        const onChange = vi.fn();
        render(<Harness initialValue={"x".repeat(MAX_PROMPT - 5)} onChange={onChange} />);

        act(() => speechMock.onTranscript?.("a long transcript"));
        await user.click(screen.getByRole("button", { name: "Insert text" }));

        expect(onChange).not.toHaveBeenCalled();
        expect(screen.getByText(/maximum length/i)).toBeInTheDocument();
        expect(screen.getByLabelText("Edit transcription")).toBeInTheDocument();
    });

    it("inserts the reviewed transcript once the prompt has room", async () => {
        const user = userEvent.setup();
        const onChange = vi.fn();
        render(<Harness initialValue={"x".repeat(MAX_PROMPT - 5)} onChange={onChange} />);

        act(() => speechMock.onTranscript?.("a long transcript"));
        await user.click(screen.getByRole("button", { name: "Insert text" }));
        expect(onChange).not.toHaveBeenCalled();

        await user.clear(screen.getByLabelText("AI message"));
        await user.type(screen.getByLabelText("AI message"), "hi");
        await user.click(screen.getByRole("button", { name: "Insert text" }));

        expect(onChange).toHaveBeenLastCalledWith("hi a long transcript");
        expect(screen.queryByLabelText("Edit transcription")).not.toBeInTheDocument();
    });
});
