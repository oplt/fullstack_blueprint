import { act, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

const streamMock = vi.hoisted(() => ({ streamChat: vi.fn() }));
const mcpMock = vi.hoisted(() => ({ listConnections: vi.fn() }));

vi.mock("./streamChat.ts", () => ({
    streamChat: streamMock.streamChat,
    buildAssistantCommand: vi.fn(),
    AssistantStreamError: class AssistantStreamError extends Error {
        readonly errorType: string;
        readonly errorReason: string | undefined;
        constructor(errorType: string, errorReason: string | undefined, message: string) {
            super(message);
            this.name = "AssistantStreamError";
            this.errorType = errorType;
            this.errorReason = errorReason;
        }
    },
}));
vi.mock("@/features/identity/authContext", () => ({ useAuth: () => ({ currentUser: { id: "user-1" } }) }));
vi.mock("@/api/mcpConnections", () => ({ listMcpConnections: mcpMock.listConnections }));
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

import { AiChatWindow } from "./AiChatWindow";
import { AiConversationsProvider } from "./conversationStore";

function renderWindow(mcpEnabled = false) {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const view = render(
        <QueryClientProvider client={client}>
            <AiConversationsProvider>
                <AiChatWindow mcpEnabled={mcpEnabled} mcpOwnerId="user-1" />
            </AiConversationsProvider>
        </QueryClientProvider>,
    );
    return { ...view, client };
}

describe("AiChatWindow", () => {
    beforeEach(() => {
        vi.clearAllMocks();
        localStorage.clear();
        sessionStorage.clear();
    });

    it("keeps New chat available before any message exists", () => {
        renderWindow();
        expect(screen.getByRole("button", { name: /new chat/i })).toBeInTheDocument();
    });

    it("offers no manual assistant or retrieval mode controls", () => {
        renderWindow();
        expect(screen.queryByRole("combobox")).not.toBeInTheDocument();
        expect(screen.queryByRole("option", { name: /documents/i })).not.toBeInTheDocument();
        expect(screen.queryByLabelText(/assistant mode/i)).not.toBeInTheDocument();
    });

    it("narrows a fresh chat to a reviewed account", async () => {
        mcpMock.listConnections.mockResolvedValue([
            {
                id: "connection",
                server_name: "github",
                status: "connected",
                available: true,
                tools: [{ id: "tool", approved: true, executable: true }],
            },
        ]);
        streamMock.streamChat.mockResolvedValue({
            content: "answer",
            conversationId: "conv-1",
            citations: [],
            retrieval: { retrievalDegraded: false, noMatches: false, memoryDegraded: false },
        });
        const user = userEvent.setup();
        renderWindow(true);
        await screen.findByRole("option", { name: "github" });
        await user.selectOptions(screen.getByLabelText("External account"), "connection");
        await user.type(screen.getByLabelText("AI message"), "find issues{Enter}");
        await waitFor(() => expect(streamMock.streamChat).toHaveBeenCalledTimes(1));
        expect(streamMock.streamChat.mock.calls[0]?.[3]).toMatchObject({ mcpConnectionId: "connection" });
    });

    it("submits every command through the same unified pipeline", async () => {
        streamMock.streamChat.mockResolvedValue({
            content: "answer",
            conversationId: "conv-1",
            citations: [],
            retrieval: { retrievalDegraded: false, noMatches: false, memoryDegraded: false },
        });
        const user = userEvent.setup();
        renderWindow();
        await user.type(screen.getByLabelText("AI message"), "create a task for tomorrow{Enter}");
        await waitFor(() => expect(streamMock.streamChat).toHaveBeenCalledTimes(1));
        const context = streamMock.streamChat.mock.calls[0]?.[3];
        expect(context).not.toHaveProperty("intentMode");
        expect(context).not.toHaveProperty("retrievalMode");
        expect(context).not.toHaveProperty("mcpConnectionId");
        expect(context.history).toEqual([]);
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
