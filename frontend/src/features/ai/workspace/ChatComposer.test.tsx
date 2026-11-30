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
        recoveries: [] as Array<{ id: string; createdAt: number; elapsedMs: number }>,
        recoveryError: "",
        listRecoveries: vi.fn(async () => []),
        recoverRecording: vi.fn(async () => true),
        discardRecovery: vi.fn(async () => true),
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

it("keeps a revoked external selection visible until the user chooses another mode", () => {
    render(
        <ChatComposer
            value="find issues"
            onChange={vi.fn()}
            onSend={vi.fn()}
            onStop={vi.fn()}
            generating={false}
            speechEnabled={false}
            mcpSources={[]}
            mcpConnectionId="revoked"
        />,
    );
    expect(screen.getByRole("combobox", { name: "External source" })).toHaveValue("revoked");
    expect(screen.getByRole("option", { name: /connection unavailable/i })).toBeDisabled();
});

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

    it("uses shared button recipes for send and stop actions", async () => {
        const { rerender } = render(
            <ChatComposer
                value="hello"
                onChange={vi.fn()}
                onSend={vi.fn()}
                onStop={vi.fn()}
                generating={false}
                speechEnabled={false}
            />,
        );
        const send = screen.getByRole("button", { name: "Send message" });
        expect(send).toHaveAttribute("data-variant", "default");
        expect(send).not.toHaveClass("ui-ai-chat-send");

        rerender(
            <ChatComposer
                value=""
                onChange={vi.fn()}
                onSend={vi.fn()}
                onStop={vi.fn()}
                generating
                speechEnabled={false}
            />,
        );
        const stop = screen.getByRole("button", { name: "Stop response" });
        expect(stop).toHaveAttribute("data-variant", "destructive");
        expect(stop).not.toHaveClass("ui-ai-chat-stop");
    });
});

describe("ChatComposer recording recovery", () => {
    it("offers recover and discard controls", async () => {
        speechMock.state.recoveries = [{ id: "recovery-1", createdAt: Date.now(), elapsedMs: 4_000 }];
        render(
            <ChatComposer
                value=""
                onChange={vi.fn()}
                onSend={vi.fn()}
                onStop={vi.fn()}
                generating={false}
                speechEnabled
                recoveryScope="user-1"
            />,
        );
        expect(screen.getByText("Recoverable recordings")).toBeInTheDocument();
        await userEvent.click(screen.getByRole("button", { name: "Recover" }));
        expect(speechMock.state.recoverRecording).toHaveBeenCalledWith("recovery-1");
        await userEvent.click(screen.getByRole("button", { name: "Discard" }));
        expect(speechMock.state.discardRecovery).toHaveBeenCalledWith("recovery-1");
        speechMock.state.recoveries = [];
    });
});
