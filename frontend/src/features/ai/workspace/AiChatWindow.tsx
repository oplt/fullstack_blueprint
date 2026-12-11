import { useCallback, useEffect, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { Trash2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { NativeSelect } from "@/components/ui/native-select";
import { AssistantHeader } from "./AssistantHeader";
import { cn } from "@/lib/utils";
import type { SpeechLimits } from "@/shared/speech/types";
import { ChatComposer } from "./ChatComposer.tsx";
import { ConversationHistory } from "./components";
import { useAssistantApproval } from "./useAssistantApproval";
import { AssistantActionCard } from "./AssistantActionCard";
import { AssistantToolActivity } from "./AssistantToolActivity";
import {
    streamChat,
    getAssistantTurnStatus,
    AssistantStreamError,
    type AssistantToolProgress,
    type ChatContextMessage,
} from "./streamChat.ts";
import { ApiError, apiFetch } from "@/lib/api";
import { listMcpConnections } from "@/api/mcpConnections";
import { queryKeys } from "@/lib/queryKeys";
import type { AssistantPageContext } from "./AiAssistantContext.tsx";
import type { AiMessage } from "./types";
import {
    MAX_CHATS,
    MAX_MESSAGES,
    useAiConversations,
    type Conversation,
    type StoredMessage,
} from "./conversationStore";

const MAX_PROMPT_LENGTH = 32_000;
const BOTTOM_THRESHOLD_PX = 80;

type AiChatPresentation = "page" | "floating" | "docked" | "fullscreen";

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
    /** Resume a conversation from elsewhere in the app (for example AI Studio). */
    resumeChatId?: string | null;
    onResumeHandled?: () => void;
    mcpEnabled?: boolean;
    mcpOwnerId?: string;
};
type PendingUpdate = { controller: AbortController; content: string };
type PendingTurn = { user: StoredMessage; assistant: AiMessage };

/** Authentication changes remount the entire chat, including microphone and pending requests. */
export function AiChatWindow(props: Props) {
    const { storageKey } = useAiConversations();
    return <ChatWorkspace key={storageKey ?? "ephemeral"} {...props} />;
}

// eslint-disable-next-line complexity
function ChatWorkspace({
    presentation = "page",
    speechEnabled = false,
    speechLimits,
    pageContext,
    contextEnabled = true,
    onToggleContext,
    onMinimize,
    onModeChange,
    onActivityChange,
    resumeChatId,
    onResumeHandled,
    mcpEnabled = false,
    mcpOwnerId,
}: Props) {
    const { t } = useTranslation();
    const [selectedMcpId, setSelectedMcpId] = useState("");
    const mcpAvailable = mcpEnabled && !!mcpOwnerId;
    const mcpConnections = useQuery({
        queryKey: queryKeys.mcp.connections(mcpOwnerId ?? ""),
        queryFn: ({ signal }) => listMcpConnections(signal),
        enabled: mcpAvailable,
        staleTime: 15_000,
    });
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
    const approvalQuery = useAssistantApproval(chat, storeUpdateChat);
    const { approval, setPending } = approvalQuery;
    const [approvalBusy, setApprovalBusy] = useState(false);
    const [approvalError, setApprovalError] = useState("");
    const [toolProgress, setToolProgress] = useState<AssistantToolProgress[]>([]);
    const [showHistory, setShowHistory] = useState(false);
    const request = useRef<AbortController | null>(null);
    const history = useRef<HTMLDivElement>(null);
    const stickToBottom = useRef(true);
    const frame = useRef<number | null>(null);
    const pending = useRef<PendingUpdate | null>(null);
    const messages: AiMessage[] = turn ? [...chat.messages, turn.user, turn.assistant] : chat.messages;
    const generating = turn !== null;
    const [voiceStatus, setVoiceStatus] = useState("idle");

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
        setSelectedMcpId("");
        // External store changes intentionally cancel an in-flight turn.
        setTurn(null);
    }, [activeChatId, clearPending]);

    function updateChat(id: string, update: (value: Conversation) => Conversation, immediate = false) {
        storeUpdateChat(id, update, immediate);
    }

    function cancelTurn() {
        const controller = request.current;
        request.current = null;
        controller?.abort();
        clearPending();
        setTurn(null);
    }

    // eslint-disable-next-line complexity
    async function decideApproval(approved: boolean) {
        if (!approval || approvalBusy) return;
        setApprovalBusy(true);
        setApprovalError("");
        try {
            const result = await apiFetch<{
                status: string;
                approval_id?: string;
                output_text?: string;
                error_code?: string;
                sources?: StoredMessage["citations"];
            }>(`/ai/runs/${approval.runId}/approvals/${approval.approvalId}`, {
                method: "POST",
                body: JSON.stringify({ approved }),
            });
            if (result.status === "awaiting_approval" && result.approval_id) {
                setPending(approval.chatId, { runId: approval.runId, approvalId: result.approval_id });
            } else if (result.status === "failed") {
                setApprovalError(result.error_code ?? "The approved action did not complete.");
            } else {
                const content =
                    result.output_text ??
                    (approved
                        ? "The approved action completed."
                        : t("ai.chat.approvalDeclined", { defaultValue: "Action declined." }));
                if (content) {
                    const message: StoredMessage = {
                        id: crypto.randomUUID(),
                        role: "assistant",
                        content,
                        citations: result.sources ?? [],
                    };
                    updateChat(
                        approval.chatId,
                        (value) => ({
                            ...value,
                            messages: [...value.messages, message].slice(-MAX_MESSAGES),
                        }),
                        true,
                    );
                }
                setPending(approval.chatId, null);
            }
        } catch {
            setApprovalError(
                t("ai.chat.approvalFailed", {
                    defaultValue: "The approval could not be processed. Try again.",
                }),
            );
        } finally {
            setApprovalBusy(false);
        }
    }

    function switchChat(id: string) {
        cancelTurn();
        setSelectedMcpId("");
        setApprovalError("");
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
        setSelectedMcpId("");
        setApprovalError("");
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
    async function send(text: string, voiceSources?: { recordingId: string; transcriptId: string }[]) {
        const voiceSource = voiceSources?.[0];
        const contextForRun = contextEnabled ? pageContext : undefined;
        // Block external account send if application context is present (one-turn limitation).
        // Show a clear action to start a new external query instead.
        if (selectedMcpId && (contextForRun || voiceSources?.length || chat.serverConversationId)) {
            setError(
                "External accounts require a new text conversation without application context. Start a new chat to use external tools.",
            );
            return;
        }
        if (selectedMcpId && chat.messages.length > 0) {
            setError("External accounts support one-turn only. Start a new chat to use external tools again.");
            return;
        }
        if (request.current || !text.trim() || text.length > MAX_PROMPT_LENGTH) return;
        const current = workspace.chats.find((item) => item.id === workspace.activeId);
        if (!current) return;
        if (current.pendingApproval) {
            setError(
                t("ai.approval.resolveFirst", {
                    defaultValue: "Resolve the pending approval before sending another command.",
                }),
            );
            return;
        }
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
        // One stable ID per user intent, persisted before the network call so a
        // reconnect can ask the server for the same turn instead of duplicating it.
        const requestId = crypto.randomUUID();
        // Retain the draft and provenance durably until a terminal success.
        updateChat(
            current.id,
            (value) => ({
                ...value,
                draft: text,
                draftVoiceSources: voiceSources ?? [],
                draftRequestId: requestId,
            }),
            true,
        );
        setError("");
        stickToBottom.current = true;
        setToolProgress([]);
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
                    requestId,
                    ...(voiceSource ? { voiceSource } : {}),
                    ...(voiceSources?.length ? { voiceSources } : {}),
                    ...(contextForRun ? { pageContext: contextForRun } : {}),
                    ...(selectedMcpId ? { mcpConnectionId: selectedMcpId } : {}),
                },
                (progress) => {
                    if (request.current !== controller) return;
                    setToolProgress((items) => {
                        const next = items.filter((item) => item.id !== progress.id);
                        return [...next, progress];
                    });
                },
            );
            if (request.current !== controller || controller.signal.aborted) return;
            if (!final.content.trim() && !final.approval) throw new Error("Empty AI response");
            updateChat(
                current.id,
                (value) => ({
                    ...value,
                    draft: "",
                    draftVoiceSources: [],
                    draftRequestId: undefined,
                    serverConversationId: final.conversationId ?? value.serverConversationId,
                    pendingApproval: final.approval
                        ? { runId: final.approval.runId, approvalId: final.approval.approvalId }
                        : undefined,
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
            setApprovalError("");
        } catch (cause) {
            if (request.current === controller && !controller.signal.aborted) {
                try {
                    const turn = await getAssistantTurnStatus(requestId, controller.signal);
                    if (turn.status === "completed" && turn.conversation_id) {
                        updateChat(
                            current.id,
                            (value) => ({
                                ...value,
                                draft: "",
                                draftRequestId: undefined,
                                serverConversationId: turn.conversation_id ?? undefined,
                            }),
                            true,
                        );
                    } else if (turn.status === "awaiting_approval") {
                        setApprovalError("The action is awaiting approval. Reload or use the pending approval card.");
                    }
                } catch {
                    // Stream error handling below remains authoritative; status
                    // refresh is only an additional replay/reconnect safeguard.
                }
                if (cause instanceof AssistantStreamError) {
                    setError(
                        cause.errorReason === "auth_required"
                            ? "Selected account needs reconnection. Open account settings and reconnect."
                            : cause.errorReason === "forbidden"
                              ? "External account use is blocked in this context. Start a new personal chat."
                              : cause.errorReason === "rate_limited"
                                ? "External account is temporarily busy. Try again shortly."
                                : cause.errorReason === "timeout"
                                  ? "The external account did not respond in time. Try again later."
                                  : cause.errorReason === "stale_catalog"
                                    ? "Selected account tools changed. Refresh the connection or choose another account."
                                    : cause.errorReason === "unavailable"
                                      ? "External account is temporarily unavailable. Try again later."
                                      : cause.errorReason === "invalid_arguments"
                                        ? "Selected account request is invalid. Refresh the connection."
                                        : "The AI response could not be completed. Your draft has been kept.",
                    );
                } else {
                    setError(
                        cause instanceof ApiError && selectedMcpId
                            ? cause.status === 404
                                ? "Selected account is unavailable. Choose another account."
                                : cause.status === 409
                                  ? "Selected account or model needs review. Refresh the connection or choose another model."
                                  : cause.status === 403
                                    ? "External account use is blocked in this context. Start a new personal chat."
                                    : "External account is temporarily unavailable. Try again later."
                            : t("ai.chat.responseFailed", {
                                  defaultValue: "The AI response could not be completed. Your draft has been kept.",
                              }),
                    );
                }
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
            <AssistantHeader
                presentation={presentation}
                pageContext={pageContext}
                contextEnabled={contextEnabled}
                onToggleContext={onToggleContext}
                showHistory={showHistory}
                onToggleHistory={() => setShowHistory((value) => !value)}
                onNewChat={newChat}
                onMinimize={onMinimize}
                onModeChange={onModeChange}
                busy={generating || voiceStatus !== "idle"}
            />
            {showHistory && (
                <div className="grid max-h-48 shrink-0 gap-2 overflow-y-auto rounded-lg border border-border p-2">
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
                <p className="min-h-0 flex-1 overflow-y-auto rounded-lg bg-muted p-3 text-base/6">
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
            <AssistantToolActivity progress={toolProgress} />
            {!generating && mcpAvailable && (
                <label className="flex items-center gap-2 text-xs/4">
                    External account
                    <NativeSelect
                        className="min-w-0 flex-1"
                        value={selectedMcpId}
                        onChange={(event) => setSelectedMcpId(event.target.value)}
                        disabled={
                            !selectedMcpId &&
                            (mcpConnections.isPending || mcpConnections.isError || !!(contextEnabled && pageContext))
                        }
                    >
                        <option value="">Automatic tools</option>
                        {mcpConnections.data
                            ?.filter(
                                (item) =>
                                    item.status === "connected" &&
                                    item.available &&
                                    item.tools.some((tool) => tool.approved && tool.executable),
                            )
                            .map((item) => (
                                <option key={item.id} value={item.id}>
                                    {item.server_name}
                                </option>
                            ))}
                    </NativeSelect>
                </label>
            )}
            {selectedMcpId && chat.messages.length > 0 && !generating && (
                <p className="text-xs/4 text-muted-foreground">
                    {t("ai.chat.externalAccountOneTurn", {
                        defaultValue:
                            "External accounts support one-turn only. Start a new chat to use external tools again.",
                    })}
                </p>
            )}
            {mcpAvailable && mcpConnections.isError && (
                <p role="alert" className="text-xs/4 text-destructive-deep">
                    External accounts could not be loaded. Refresh before selecting one.
                </p>
            )}
            {error && (
                <p role="alert" className="text-xs/4 text-destructive-deep">
                    {error}
                </p>
            )}
            {chat.pendingApproval && !approval && (
                <div
                    role={approvalQuery.isError ? "alert" : "status"}
                    className="rounded-lg border border-border p-3 text-sm/5"
                >
                    {approvalQuery.isError
                        ? t("ai.approval.unavailable", {
                              defaultValue: "Current operation details could not be loaded. Approval is unavailable.",
                          })
                        : t("ai.approval.loading", { defaultValue: "Loading current approval details…" })}
                    {approvalQuery.isError && (
                        <Button type="button" variant="outline" onClick={() => void approvalQuery.refetch()}>
                            {t("common.retry", { defaultValue: "Retry" })}
                        </Button>
                    )}
                </div>
            )}
            {approval && (
                <AssistantActionCard
                    proposal={approval}
                    busy={approvalBusy || approvalQuery.isFetching}
                    error={approvalError}
                    onResolve={(approved) => void decideApproval(approved)}
                />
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
                onSend={(text, voiceSources) => {
                    void send(text, voiceSources);
                }}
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
