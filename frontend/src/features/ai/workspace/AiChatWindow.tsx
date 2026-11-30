import { useCallback, useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { Bot, Globe2, History, Maximize2, Minimize2, Plus, Trash2 } from "lucide-react";
import { z } from "zod";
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

const MAX_CHATS = 10;
const MAX_MESSAGES = 40;
const MAX_PROMPT_LENGTH = 32_000;
const MAX_STORED_LENGTH = 1_000_000;
const BOTTOM_THRESHOLD_PX = 80;
const STORAGE_PREFIX = "blueprint:ai-chat:v1:";

const storedMessage = z.object({
    id: z.string().min(1),
    role: z.enum(["user", "assistant"]),
    content: z.string(),
    citations: z.array(
        z.object({
            id: z.string().min(1),
            title: z.string().min(1),
            url: z.string().optional(),
            snippet: z.string().optional(),
            sourceType: z.string().optional(),
            documentId: z.string().optional(),
            recordingId: z.string().optional(),
            pageNumber: z.number().nullable().optional(),
            indexRevisionId: z.string().nullable().optional(),
        }),
    ),
    voiceSource: z.object({ recordingId: z.string().min(1), transcriptId: z.string().min(1) }).optional(),
    voiceSources: z.array(z.object({ recordingId: z.string().min(1), transcriptId: z.string().min(1) })).optional(),
    retrievalDegraded: z.boolean().optional(),
    noMatches: z.boolean().optional(),
    memoryDegraded: z.boolean().optional(),
});
const storedChat = z.object({
    id: z.string().min(1),
    draft: z.string().max(MAX_PROMPT_LENGTH),
    messages: z.array(storedMessage).max(MAX_MESSAGES),
    serverConversationId: z.string().min(1).optional(),
    draftVoiceSources: z
        .array(z.object({ recordingId: z.string().min(1), transcriptId: z.string().min(1) }))
        .max(16)
        .optional(),
});
const storedWorkspace = z.object({
    version: z.literal(1),
    activeId: z.string(),
    chats: z.array(storedChat).min(1).max(MAX_CHATS),
});

type StoredMessage = z.infer<typeof storedMessage>;
type Chat = z.infer<typeof storedChat>;
type Workspace = z.infer<typeof storedWorkspace>;
type Props = {
    presentation?: "page" | "inline" | "floating";
    speechEnabled?: boolean;
    speechLimits?: SpeechLimits;
    pageContext?: AssistantPageContext;
    contextEnabled?: boolean;
    onToggleContext?: () => void;
    onMinimize?: () => void;
    onExpand?: () => void;
    onActivityChange?: (activity: { generating: boolean; speechStatus: string }) => void;
    retrievalMode?: "auto" | "required" | "disabled";
    onRetrievalModeChange?: (mode: "auto" | "required" | "disabled") => void;
};
type PendingUpdate = { controller: AbortController; content: string };
type PendingTurn = { user: StoredMessage; assistant: AiMessage };

function emptyChat(): Chat {
    return { id: crypto.randomUUID(), draft: "", messages: [] };
}

function emptyWorkspace(): Workspace {
    const chat = emptyChat();
    return { version: 1, activeId: chat.id, chats: [chat] };
}

function loadWorkspace(key: string | null): Workspace {
    if (key && typeof window !== "undefined") {
        try {
            const raw = window.localStorage.getItem(key);
            if (raw && raw.length <= MAX_STORED_LENGTH) {
                const result = storedWorkspace.safeParse(JSON.parse(raw));
                if (result.success) {
                    const { chats, activeId } = result.data;
                    const valid =
                        chats.some((chat) => chat.id === activeId) &&
                        new Set(chats.map((chat) => chat.id)).size === chats.length &&
                        chats.every(
                            (chat) =>
                                chat.messages.length % 2 === 0 &&
                                chat.messages.every(
                                    (message, index) => message.role === (index % 2 === 0 ? "user" : "assistant"),
                                ),
                        );
                    if (valid) return result.data;
                }
            }
        } catch {
            // Invalid or unavailable browser storage must not prevent chat.
        }
    }
    return emptyWorkspace();
}

/** Authentication changes remount the entire chat, including microphone and pending requests. */
export function AiChatWindow(props: Props) {
    const { currentUser, isAuthenticated } = useAuth();
    // The current /ai/stream endpoint is personal (tenant_id = user.id).
    const storageKey =
        isAuthenticated && currentUser?.id ? `${STORAGE_PREFIX}${encodeURIComponent(currentUser.id)}` : null;
    return (
        <ChatWorkspace key={storageKey ?? "ephemeral"} storageKey={storageKey} mcpUserId={currentUser?.id} {...props} />
    );
}

// eslint-disable-next-line complexity
function ChatWorkspace({
    presentation = "page",
    speechEnabled = false,
    speechLimits,
    storageKey,
    mcpUserId,
    pageContext,
    contextEnabled = true,
    onToggleContext,
    onMinimize,
    onExpand,
    onActivityChange,
    retrievalMode = "auto",
    onRetrievalModeChange,
}: Props & { storageKey: string | null; mcpUserId?: string }) {
    const { t } = useTranslation();
    const [workspace, setWorkspace] = useState(() => loadWorkspace(storageKey));
    const workspaceRef = useRef(workspace);
    const [turn, setTurn] = useState<PendingTurn | null>(null);
    const [error, setError] = useState("");
    const [storageError, setStorageError] = useState(false);
    const [showHistory, setShowHistory] = useState(false);
    const request = useRef<AbortController | null>(null);
    const history = useRef<HTMLDivElement>(null);
    const stickToBottom = useRef(true);
    const frame = useRef<number | null>(null);
    const pending = useRef<PendingUpdate | null>(null);
    const saveTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
    const dirty = useRef(false);
    const chat = workspace.chats.find((item) => item.id === workspace.activeId)!;
    const messages: AiMessage[] = turn ? [...chat.messages, turn.user, turn.assistant] : chat.messages;
    const generating = turn !== null;
    const [voiceStatus, setVoiceStatus] = useState("idle");
    const [mcpConnectionId, setMcpConnectionId] = useState("");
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

    const flushSave = useCallback((): boolean => {
        if (saveTimer.current !== null) clearTimeout(saveTimer.current);
        saveTimer.current = null;
        if (!storageKey || !dirty.current) return true;
        try {
            const serialized = JSON.stringify(workspaceRef.current);
            if (serialized.length > MAX_STORED_LENGTH) throw new Error("Chat storage limit reached");
            window.localStorage.setItem(storageKey, serialized);
            dirty.current = false;
            return true;
        } catch {
            return false;
        }
    }, [storageKey]);

    const commit = useCallback(
        (next: Workspace, immediate = false) => {
            workspaceRef.current = next;
            setWorkspace(next);
            if (!storageKey) return;
            dirty.current = true;
            if (saveTimer.current !== null) clearTimeout(saveTimer.current);
            if (immediate) setStorageError(!flushSave());
            else saveTimer.current = setTimeout(() => setStorageError(!flushSave()), 250);
        },
        [flushSave, storageKey],
    );

    useEffect(() => {
        const onPageHide = () => {
            flushSave();
        };
        window.addEventListener("pagehide", onPageHide);
        return () => {
            window.removeEventListener("pagehide", onPageHide);
            request.current?.abort();
            request.current = null;
            clearPending();
            flushSave();
        };
    }, [clearPending, flushSave]);

    useEffect(() => {
        const element = history.current;
        if (element && stickToBottom.current) element.scrollTop = element.scrollHeight;
    }, [workspace, turn]);

    function updateChat(id: string, update: (value: Chat) => Chat, immediate = false) {
        const previous = workspaceRef.current;
        commit({ ...previous, chats: previous.chats.map((item) => (item.id === id ? update(item) : item)) }, immediate);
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
        commit({ ...workspaceRef.current, activeId: id }, true);
        setShowHistory(false);
    }

    function newChat() {
        if (workspaceRef.current.chats.length >= MAX_CHATS) {
            setShowHistory(true);
            setError(
                t("ai.chat.localChatLimit", { defaultValue: "Local chat limit reached. Delete an old chat first." }),
            );
            return;
        }
        cancelTurn();
        setError("");
        stickToBottom.current = true;
        const next = emptyChat();
        commit({ version: 1, activeId: next.id, chats: [next, ...workspaceRef.current.chats] }, true);
        setShowHistory(false);
    }

    function deleteChat(id: string) {
        const previous = workspaceRef.current;
        const remaining = previous.chats.filter((item) => item.id !== id);
        if (id === previous.activeId) {
            cancelTurn();
            setError("");
            stickToBottom.current = true;
        }
        if (remaining.length === 0) commit(emptyWorkspace(), true);
        else
            commit(
                {
                    version: 1,
                    activeId: id === previous.activeId ? remaining[0]!.id : previous.activeId,
                    chats: remaining,
                },
                true,
            );
    }

    function clearLocalChats() {
        cancelTurn();
        setError("");
        stickToBottom.current = true;
        if (saveTimer.current !== null) clearTimeout(saveTimer.current);
        saveTimer.current = null;
        dirty.current = false;
        const next = emptyWorkspace();
        workspaceRef.current = next;
        setWorkspace(next);
        setShowHistory(false);
        try {
            if (storageKey) window.localStorage.removeItem(storageKey);
            setStorageError(false);
        } catch {
            setStorageError(true);
        }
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
        const current = workspaceRef.current.chats.find((item) => item.id === workspaceRef.current.activeId);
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
                if (selectedMcpConnectionId) setMcpConnectionId("");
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
                    : presentation === "inline"
                      ? "m-0 h-auto w-full max-w-none p-3"
                      : "m-0 h-full w-full max-w-none overflow-hidden p-3",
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
                    {onExpand && (
                        <Button
                            type="button"
                            variant="ghost"
                            size="icon-sm"
                            aria-label={t("ai.assistant.expand", { defaultValue: "Open full AI workspace" })}
                            onClick={onExpand}
                        >
                            <Maximize2 />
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
