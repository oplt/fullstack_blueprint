import { act, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

const streamMock = vi.hoisted(() => ({ streamChat: vi.fn() }));

vi.mock("./streamChat.ts", () => ({ streamChat: streamMock.streamChat }));
vi.mock("@/features/integrations/mcp/api", () => ({ listConnections: vi.fn().mockResolvedValue([]) }));
vi.mock("@/features/platform/hooks", () => ({ usePlatformMetadata: () => ({ data: { available_features: [] } }) }));
vi.mock("@/shared/speech/useInlineVoice", () => ({
    useInlineVoice: () => ({
        waveformRef: { current: null },
        status: "idle",
        elapsedMs: 0,
        error: "",
        canRetry: false,
        start: vi.fn(),
        stop: vi.fn(),
        togglePause: vi.fn(),
        cancel: vi.fn(),
        retry: vi.fn(),
    }),
}));

import { listConnections } from "@/features/integrations/mcp/api";
import { AiChatWindow } from "./AiChatWindow";

function renderWindow() {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    return render(
        <QueryClientProvider client={client}>
            <AiChatWindow />
        </QueryClientProvider>,
    );
}

describe("AiChatWindow new chat", () => {
    beforeEach(() => {
        vi.clearAllMocks();
    });

    it("keeps New chat available before any message exists", () => {
        renderWindow();
        expect(screen.getByRole("button", { name: /new chat/i })).toBeInTheDocument();
    });

    it("does not call the MCP connections endpoint while MCP is disabled", () => {
        renderWindow();
        expect(screen.getByRole("button", { name: /new chat/i })).toBeInTheDocument();
        expect(listConnections).not.toHaveBeenCalled();
    });

    it("discards an in-flight response when a new chat starts", async () => {
        const user = userEvent.setup();
        let resolveStream: (value: string) => void = () => undefined;
        let pushDelta: (value: string) => void = () => undefined;
        streamMock.streamChat.mockImplementation((_text: string, onDelta: (value: string) => void) => {
            pushDelta = onDelta;
            return new Promise<string>((resolve) => {
                resolveStream = resolve;
            });
        });

        renderWindow();

        await user.type(screen.getByLabelText("AI message"), "hello{Enter}");
        await waitFor(() => expect(streamMock.streamChat).toHaveBeenCalledTimes(1));

        await user.click(screen.getByRole("button", { name: /new chat/i }));

        act(() => pushDelta("stale partial"));
        await act(async () => {
            resolveStream("stale final answer");
        });

        await waitFor(() => {
            expect(screen.getByText(/how can i help you today/i)).toBeInTheDocument();
        });
        expect(screen.queryByText("stale final answer")).not.toBeInTheDocument();
        expect(screen.queryByText("stale partial")).not.toBeInTheDocument();
    });
});
