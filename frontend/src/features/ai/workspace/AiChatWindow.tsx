import { useCallback, useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import {
    Bot,
    Globe2,
    History,
    Maximize2,
    Minimize,
    Minimize2,
    PanelRight,
    PanelRightClose,
    Plus,
    Trash2,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { NativeSelect } from "@/components/ui/native-select";
import { cn } from "@/lib/utils";
import { useAuth } from "@/features/identity/authContext";
import type { SpeechLimits } from "@/shared/speech/types";
import { ChatComposer } from "./ChatComposer.tsx";
import { ConversationHistory } from "./components";
import { streamChat, type ChatContextMessage } from "./streamChat.ts";
import type { AssistantPageContext } from "./AiAssistantContext.tsx";
import type { AiMessage } from "./types";
import { useQuery } from "@tanstack/react-query";
import { listConnections } from "@/features/integrations/mcp/api";
import { usePlatformMetadata } from "@/features/platform/hooks";
import { queryKeys } from "@/lib/queryKeys";
import {
    MAX_CHATS,
    MAX_MESSAGES,
    useAiConversations,
    type Conversation,
    type StoredMessage,
} from "./conversationStore";

const MAX_PROMPT_LENGTH = 32_000;
const BOTTOM_THRESHOLD_PX = 80;

export type AiChatPresentation = "page" | "floating" | "docked" | "fullscreen";

type Props = {
    presentation?: AiChatPresentation;
    speechEnabled?: boolean;
    speechLimits?: SpeechLimits;
    pageContext?: AssistantPageContext;
    contextEnabled?: boolean;
    onToggleContext?: () => void;
    onMinimize?: () => void;
    onModeChange?: (mode: Exclude<AiChatPresentation, "page">) => void;
    onActivityChange?: (activity: { generating: boolean; speechStatus: string }) => void;
    retrievalMode?: "auto" | "required" | "disabled";
    onRetrievalModeChange?: (mode: "auto" | "required" | "disabled") => void;
    /** Resume a conversation from elsewhere in the app (for example AI Studio). */
    resumeChatId?: string | null;
    onResumeHandled?: () => void;
};
type PendingUpdate = { controller: AbortController; content: string };
type PendingTurn = { user: StoredMessage; assistant: AiMessage };

/** Authentication changes remount the entire chat, including microphone and pending requests. */
export function AiChatWindow(props: Props) {
    const { currentUser } = useAuth();
    const { storageKey } = useAiConversations();
    // The current /ai/stream endpoint is personal (tenant_id = user.id).
    return <ChatWorkspace key={storageKey ?? "ephemeral"} mcpUserId={currentUser?.id} {...props} />;
}

// eslint-disable-next-line complexity
function ChatWorkspace({
    presentation = "page",
    speechEnabled = false,
    speechLimits,
    mcpUserId,
    pageContext,
    contextEnabled = true,
    onToggleContext,
    onMinimize,
    onModeChange,
    onActivityChange,
    retrievalMode = "auto",
    onRetrievalModeChange,
    resumeChatId,
    onResumeHandled,
}: Props & { mcpUserId?: string }) {
    const { t } = useTranslation();
    const {
        workspace,
        storageKey,
        activeChat: chat,
        storageError,
        updateChat: storeUpdateChat,
        switchChat: storeSwitchChat,
        newChat: storeNewChat,
        deleteChat: storeDeleteChat,
        clearLocalChats: storeClearLocalChats,
    } = useAiConversations();
    const [turn, setTurn] = useState<PendingTurn | null>(null);
    const [error, setError] = useState("");
    const [showHistory, setShowHistory] = useState(false);
    const request = useRef<AbortController | null>(null);
    const history = useRef<HTMLDivElement>(null);
    const stickToBottom = useRef(true);
    const frame = useRef<number | null>(null);
    const pending = useRef<PendingUpdate | null>(null);
    const messages: AiMessage[] = turn ? [...chat.messages, turn.user, turn.assistant] : chat.messages;
    const generating = turn !== null;
    const [voiceStatus, setVoiceStatus] = useState("idle");
    const mcpConnectionId = chat.mcpConnectionId ?? "";
    const { data: platformMetadata } = usePlatformMetadata();
    const mcpEnabled = platformMetadata?.available_features?.includes("mcp") ?? false;
    const mcpConnections = useQuery({
        queryKey: queryKeys.mcp.connections(mcpUserId ?? "anonymous"),
        queryFn: ({ signal }) => listConnections(signal),
        enabled: Boolean(mcpUserId) && mcpEnabled,
        retry: false,
        staleTime: 15_000,
    });
    const mcpSources = (mcpConnections.data ?? [])
        .filter(
            (connection) =>
                connection.available &&
                connection.status === "connected" &&
                connection.tools.some((tool) => tool.approved),
        )
        .map((connection) => ({
            id: connection.id,
            label: connection.server_name,
            toolCount: connection.tools.filter((tool) => tool.approved).length,
        }));

    useEffect(() => {
        onActivityChange?.({ generating, speechStatus: voiceStatus });
    }, [generating, onActivityChange, voiceStatus]);

    const clearPending = useCallback(() => {
        if (frame.current !== null) cancelAnimationFrame(frame.current);
        frame.current = null;
        pending.current = null;
    }, []);

    useEffect(() => {
        return () => {
            request.current?.abort();
            request.current = null;
            clearPending();
        };
    }, [clearPending]);

    useEffect(() => {
        const element = history.current;
        if (element && stickToBottom.current) element.scrollTop = element.scrollHeight;
    }, [workspace, turn]);

    useEffect(() => {
        if (!resumeChatId) return;
        storeSwitchChat(resumeChatId);
        // The request comes from another surface, not from this render.
        // eslint-disable-next-line react-hooks/set-state-in-effect
        setShowHistory(false);
        stickToBottom.current = true;
        onResumeHandled?.();
    }, [onResumeHandled, resumeChatId, storeSwitchChat]);

    const activeChatId = chat.id;
    const previousActiveChatId = useRef(activeChatId);
    useEffect(() => {
        if (previousActiveChatId.current === activeChatId) return;
        previousActiveChatId.current = activeChatId;
        request.current?.abort();
        request.current = null;
        clearPending();
        // External store changes intentionally cancel an in-flight turn.
        setTurn(null);
    }, [activeChatId, clearPending]);

    function updateChat(id: string, update: (value: Conversation) => Conversation, immediate = false) {
        storeUpdateChat(id, update, immediate);
    }

    function setMcpConnectionId(next: string) {
        updateChat(chat.id, (value) => ({
            ...value,
            assistantMode: next ? "mcp" : "native",
            mcpConnectionId: next || null,
        }));
    }

    function cancelTurn() {
        const controller = request.current;
        request.current = null;
        controller?.abort();
        clearPending();
        setTurn(null);
    }

    function switchChat(id: string) {
        cancelTurn();
        setError("");
        stickToBottom.current = true;
        storeSwitchChat(id);
        setShowHistory(false);
    }

    function newChat() {
        if (workspace.chats.length >= MAX_CHATS) {
            setShowHistory(true);
            setError(
                t("ai.chat.localChatLimit", { defaultValue: "Local chat limit reached. Delete an old chat first." }),
            );
            return;
        }
        cancelTurn();
        setError("");
        stickToBottom.current = true;
        storeNewChat();
        setShowHistory(false);
    }

    function deleteChat(id: string) {
        if (id === chat.id) {
            cancelTurn();
            setError("");
            stickToBottom.current = true;
        }
        storeDeleteChat(id);
    }

    function clearLocalChats() {
        cancelTurn();
        setError("");
        stickToBottom.current = true;
        setShowHistory(false);
        storeClearLocalChats();
    }

    function scheduleStreamingUpdate(controller: AbortController, content: string) {
        pending.current = { controller, content };
        if (frame.current !== null) return;
        frame.current = requestAnimationFrame(() => {
            frame.current = null;
            const next = pending.current;
            pending.current = null;
            if (!next || request.current !== next.controller) return;
            setTurn((value) =>
                value ? { ...value, assistant: { ...value.assistant, content: next.content } } : value,
            );
        });
    }

    // eslint-disable-next-line complexity
    async function send(
        text: string,
        voiceSources?: { recordingId: string; transcriptId: string }[],
        selectedMcpConnectionId?: string,
    ) {
        const voiceSource = voiceSources?.[0];
        const contextForRun = contextEnabled ? pageContext : undefined;
        if (request.current || !text.trim() || text.length > MAX_PROMPT_LENGTH) return;
        if (
            selectedMcpConnectionId &&
            (!mcpEnabled ||
                mcpConnections.isError ||
                !mcpSources.some((source) => source.id === selectedMcpConnectionId))
        ) {
            setError("The selected external connection is unavailable. Choose a connection or Blueprint tools only.");
            return;
        }
        const current = workspace.chats.find((item) => item.id === workspace.activeId);
        if (!current) return;
        const controller = new AbortController();
        request.current = controller;
        const user: StoredMessage = {
            id: crypto.randomUUID(),
            role: "user",
            content: text,
            citations: [],
            ...(voiceSource ? { voiceSource } : {}),
            ...(voiceSources?.length ? { voiceSources } : {}),
        };
        const assistant: StoredMessage = { id: crypto.randomUUID(), role: "assistant", content: "", citations: [] };
        // Retain the draft and provenance durably until a terminal success.
        updateChat(
            current.id,
            (value) => ({
                ...value,
                draft: text,
                draftVoiceSources: voiceSources ?? [],
                assistantMode: selectedMcpConnectionId ? "mcp" : "native",
                mcpConnectionId: selectedMcpConnectionId ?? null,
            }),
            true,
        );
        setError("");
        stickToBottom.current = true;
        setTurn({ user, assistant: { ...assistant, streaming: true } });
        const context: ChatContextMessage[] = current.messages.map(({ role, content, voiceSource, voiceSources }) => ({
            role,
            content,
            ...(voiceSource ? { voiceSource } : {}),
            ...(voiceSources?.length ? { voiceSources } : {}),
        }));
        try {
            // The existing ChatComposer only emits text. Do not infer recording IDs.
            const final = await streamChat(
                text,
                (content) => {
                    if (request.current === controller) scheduleStreamingUpdate(controller, content);
                },
                controller.signal,
                {
                    history: context,
                    conversationId: current.serverConversationId,
                    ...(voiceSource ? { voiceSource } : {}),
                    ...(voiceSources?.length ? { voiceSources } : {}),
                    ...(contextForRun ? { pageContext: contextForRun } : {}),
                    retrievalMode,
                    mcpConnectionId: selectedMcpConnectionId,
                },
            );
            if (request.current !== controller || controller.signal.aborted) return;
            if (!final.content.trim()) throw new Error("Empty AI response");
            updateChat(
                current.id,
                (value) => ({
                    ...value,
                    draft: "",
                    draftVoiceSources: [],
                    serverConversationId: final.conversationId ?? value.serverConversationId,
                    messages: [
                        ...value.messages,
                        user,
                        {
                            ...assistant,
                            content: final.content,
                            citations: final.citations,
                            retrievalDegraded: final.retrieval.retrievalDegraded,
                            noMatches: final.retrieval.noMatches,
                            memoryDegraded: final.retrieval.memoryDegraded,
                        },
                    ].slice(-MAX_MESSAGES),
                }),
                true,
            );
        } catch {
            if (request.current === controller && !controller.signal.aborted) {
                setError(
                    t("ai.chat.responseFailed", {
                        defaultValue: "The AI response could not be completed. Your draft has been kept.",
                    }),
                );
            }
        } finally {
            if (request.current === controller) {
                request.current = null;
                clearPending();
                setTurn(null);
            }
        }
    }

    return (
        <section
            id="ai-chat"
            data-presentation={presentation}
            className={cn(
                "flex min-w-0 min-h-0 w-full flex-col gap-4 overflow-wrap-anywhere",
                presentation === "page"
                    ? "my-4 mx-auto max-w-(--container-readable) p-4"
                    : cn("m-0 h-full w-full max-w-none p-3", presentation === "floating" && "overflow-hidden"),
            )}
            aria-label={t("ai.chat.title", { defaultValue: "AI Assistant" })}
        >
            <header className="flex items-center justify-between gap-3">
                <div className="flex items-center gap-3">
                    <Bot aria-hidden="true" />
                    <h2 className="text-base/6 font-semibold">
                        {t("ai.chat.title", { defaultValue: "AI Assistant" })}
                    </h2>
                </div>
                <div className="flex items-center gap-2">
                    {onToggleContext && (
                        <Button
                            type="button"
                            variant={contextEnabled ? "secondary" : "ghost"}
                            size="sm"
                            aria-pressed={contextEnabled}
                            title={t("ai.chat.contextTitle", {
                                defaultValue: "Include current page context",
                            })}
                            onClick={onToggleContext}
                        >
                            <Globe2 />
                            {contextEnabled
                                ? pageContext?.projectId
                                    ? `${pageContext.module} · ${pageContext.projectId.slice(0, 8)}`
                                    : (pageContext?.module ?? "context")
                                : t("ai.chat.contextOff", { defaultValue: "Context off" })}
                        </Button>
                    )}
                    {onRetrievalModeChange && (
                        <NativeSelect
                            aria-label={t("ai.chat.retrievalMode", {
                                defaultValue: "Document retrieval",
                            })}
                            value={retrievalMode}
                            onChange={(event) =>
                                onRetrievalModeChange(event.target.value as "auto" | "required" | "disabled")
                            }
                        >
                            <option value="auto">{t("ai.chat.retrievalAuto", { defaultValue: "Auto" })}</option>
                            <option value="required">
                                {t("ai.chat.retrievalRequired", {
                                    defaultValue: "Required",
                                })}
                            </option>
                            <option value="disabled">{t("ai.chat.retrievalOff", { defaultValue: "Off" })}</option>
                        </NativeSelect>
                    )}
                    <Button
                        type="button"
                        variant="ghost"
                        size="sm"
                        aria-expanded={showHistory}
                        onClick={() => setShowHistory((value) => !value)}
                    >
                        <History /> {t("ai.chat.history", { defaultValue: "History" })}
                    </Button>
                    <Button type="button" variant="ghost" size="sm" onClick={newChat}>
                        <Plus /> {t("ai.chat.newChat", { defaultValue: "New chat" })}
                    </Button>
                    {onMinimize && (
                        <Button
                            type="button"
                            variant="ghost"
                            size="icon-sm"
                            aria-label={t("ai.assistant.minimize", { defaultValue: "Minimize assistant" })}
                            onClick={onMinimize}
                        >
                            <Minimize2 />
                        </Button>
                    )}
                    {onModeChange && presentation !== "page" && (
                        <Button
                            type="button"
                            variant="ghost"
                            size="icon-sm"
                            aria-label={
                                presentation === "docked"
                                    ? t("ai.assistant.undock", { defaultValue: "Undock assistant" })
                                    : presentation === "fullscreen"
                                      ? t("ai.assistant.undock", { defaultValue: "Undock assistant" })
                                      : t("ai.assistant.dock", { defaultValue: "Dock assistant" })
                            }
                            onClick={() => onModeChange(presentation === "floating" ? "docked" : "floating")}
                        >
                            {presentation === "floating" ? <PanelRight /> : <PanelRightClose />}
                        </Button>
                    )}
                    {onModeChange && presentation !== "page" && (
                        <Button
                            type="button"
                            variant="ghost"
                            size="icon-sm"
                            aria-label={
                                presentation === "fullscreen"
                                    ? t("ai.assistant.exitFullscreen", { defaultValue: "Exit fullscreen" })
                                    : t("ai.assistant.fullscreen", { defaultValue: "Open fullscreen" })
                            }
                            onClick={() => onModeChange(presentation === "fullscreen" ? "floating" : "fullscreen")}
                        >
                            {presentation === "fullscreen" ? <Minimize /> : <Maximize2 />}
                        </Button>
                    )}
                </div>
            </header>
            {showHistory && (
                <div className="grid gap-2 rounded-lg border border-border p-2">
                    {workspace.chats.map((item) => (
                        <div key={item.id} className="flex items-center gap-2">
                            <Button
                                type="button"
                                variant={item.id === chat.id ? "secondary" : "ghost"}
                                size="sm"
                                className="min-w-0 flex-1 justify-start"
                                aria-pressed={item.id === chat.id}
                                onClick={() => switchChat(item.id)}
                            >
                                <span className="truncate">
                                    {item.messages[0]?.content.slice(0, 80) ||
                                        item.draft.slice(0, 80) ||
                                        t("ai.chat.untitled", { defaultValue: "Untitled chat" })}
                                </span>
                            </Button>
                            <Button
                                type="button"
                                variant="ghost"
                                size="icon"
                                aria-label={t("ai.chat.deleteLocalChat", { defaultValue: "Delete local chat" })}
                                onClick={() => deleteChat(item.id)}
                            >
                                <Trash2 />
                            </Button>
                        </div>
                    ))}
                    <Button type="button" variant="outline" size="sm" onClick={clearLocalChats}>
                        {t("ai.chat.clearLocalChats", { defaultValue: "Clear all local chats" })}
                    </Button>
                </div>
            )}
            {messages.length === 0 ? (
                <p className="rounded-lg bg-muted p-3 text-base/6">
                    {t("ai.chat.greeting", { defaultValue: "How can I help you today?" })}
                </p>
            ) : (
                <div
                    ref={history}
                    className={cn(
                        "min-w-0 min-h-0 overflow-y-auto overflow-wrap-anywhere",
                        presentation === "page" ? "max-h-[32rem]" : "flex-1",
                    )}
                    onScroll={(event) => {
                        const element = event.currentTarget;
                        stickToBottom.current =
                            element.scrollHeight - element.scrollTop - element.clientHeight < BOTTOM_THRESHOLD_PX;
                    }}
                >
                    <ConversationHistory messages={messages} />
                </div>
            )}
            {error && (
                <p role="alert" className="text-xs/4 text-destructive-deep">
                    {error}
                </p>
            )}
            {storageError && (
                <p role="alert" className="text-xs/4 text-destructive-deep">
                    {t("ai.chat.storageFailed", {
                        defaultValue:
                            "Browser storage could not be updated. Changes may not survive reload. Delete old chats or copy your draft.",
                    })}
                </p>
            )}
            <ChatComposer
                key={chat.id}
                recoveryScope={storageKey ?? undefined}
                value={generating ? "" : chat.draft}
                onChange={(draft) => updateChat(chat.id, (value) => ({ ...value, draft }))}
                onSend={(text, voiceSources, selectedSource) => {
                    void send(text, voiceSources, selectedSource);
                }}
                mcpSources={mcpSources}
                mcpConnectionId={mcpConnectionId}
                onMcpConnectionChange={setMcpConnectionId}
                initialVoiceSources={chat.draftVoiceSources ?? []}
                onVoiceSourcesChange={(sources) =>
                    updateChat(chat.id, (value) => ({
                        ...value,
                        draftVoiceSources: sources,
                    }))
                }
                onStop={() => {
                    cancelTurn();
                    setError(
                        t("ai.chat.responseStopped", { defaultValue: "Response stopped. Your draft has been kept." }),
                    );
                }}
                generating={generating}
                speechEnabled={speechEnabled}
                speechLimits={speechLimits}
                onVoiceStatusChange={setVoiceStatus}
            />
            <p className={cn("text-xs text-muted-foreground", presentation === "floating" && "hidden")}>
                {storageKey
                    ? t("ai.chat.localPersistence", {
                          defaultValue:
                              "Chats and drafts are saved on this browser, not synced or encrypted by the app. Recent completed turns are sent as context. Avoid sensitive information on shared devices. Clearing local chats does not delete server runs.",
                      })
                    : t("ai.chat.ephemeralContext", {
                          defaultValue:
                              "Recent completed turns are sent as context. Chats are not saved without an authenticated account.",
                      })}
            </p>
        </section>
    );
}
