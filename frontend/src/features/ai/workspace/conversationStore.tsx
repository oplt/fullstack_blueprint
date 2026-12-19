/* eslint-disable react-refresh/only-export-components */
import { fitsPrompt } from "./promptLength";
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { z } from "zod";
import { useAuth } from "@/features/identity/authContext";

export const MAX_CHATS = 10;
export const MAX_MESSAGES = 40;
const MAX_STORED_LENGTH = 1_000_000;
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
    pendingApproval: z.object({ runId: z.string().min(1), approvalId: z.string().min(1) }).optional(),
    id: z.string().min(1),
    draft: z.string().refine(fitsPrompt),
    messages: z.array(storedMessage).max(MAX_MESSAGES),
    serverConversationId: z.string().min(1).optional(),
    draftRequestId: z.string().min(1).optional(),
    sessionOnly: z.boolean().default(false),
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

export type StoredMessage = z.infer<typeof storedMessage>;
export type Conversation = z.infer<typeof storedChat>;
export type ConversationWorkspace = z.infer<typeof storedWorkspace>;
export type ConversationSummary = {
    id: string;
    title: string;
    messageCount: number;
    active: boolean;
};

export function storageKeyForUser(userId?: string | null): string | null {
    return userId ? `${STORAGE_PREFIX}${encodeURIComponent(userId)}` : null;
}

export function emptyConversation(): Conversation {
    return {
        id: crypto.randomUUID(),
        draft: "",
        messages: [],
        sessionOnly: false,
    };
}

export function emptyWorkspace(): ConversationWorkspace {
    const conversation = emptyConversation();
    return { version: 1, activeId: conversation.id, chats: [conversation] };
}

function isValidWorkspace(workspace: ConversationWorkspace): boolean {
    const { chats, activeId } = workspace;
    const rolesAreOrdered = (messages: Conversation["messages"]) =>
        messages.length % 2 === 0 &&
        messages.every((message, index) => message.role === (index % 2 === 0 ? "user" : "assistant"));
    return (
        chats.some((conversation) => conversation.id === activeId) &&
        new Set(chats.map((conversation) => conversation.id)).size === chats.length &&
        chats.every((conversation) => rolesAreOrdered(conversation.messages))
    );
}

/**
 * Legacy workspaces stored a manual MCP selection. That mode no longer exists,
 * but external turns were deliberately session-only, so keep that privacy
 * guarantee when migrating historic conversations.
 */
function migrateLegacyWorkspace(value: unknown): unknown {
    if (!value || typeof value !== "object" || !("chats" in value)) return value;
    const workspace = value as { chats?: unknown };
    if (!Array.isArray(workspace.chats)) return value;
    return {
        ...value,
        chats: workspace.chats.map((chat) => {
            if (!chat || typeof chat !== "object") return chat;
            const rest = { ...(chat as Record<string, unknown>) };
            const assistantMode = rest.assistantMode;
            delete rest.assistantMode;
            delete rest.mcpConnectionId;
            if (assistantMode !== "mcp") return rest;
            return { ...rest, sessionOnly: true };
        }),
    };
}

export function loadWorkspace(key: string | null): ConversationWorkspace {
    if (!key || typeof window === "undefined") return emptyWorkspace();
    try {
        const raw = window.sessionStorage.getItem(key) ?? window.localStorage.getItem(key);
        if (!raw || raw.length > MAX_STORED_LENGTH) return emptyWorkspace();
        const result = storedWorkspace.safeParse(migrateLegacyWorkspace(JSON.parse(raw)));
        return result.success && isValidWorkspace(result.data) ? result.data : emptyWorkspace();
    } catch {
        // Invalid or unavailable browser storage must not prevent chat.
        return emptyWorkspace();
    }
}

export function conversationTitle(conversation: Conversation): string {
    const first = conversation.messages[0]?.content.trim();
    if (first) return first.slice(0, 80);
    const draft = conversation.draft.trim();
    if (draft) return draft.slice(0, 80);
    return "Untitled chat";
}

export function summarizeWorkspace(workspace: ConversationWorkspace): ConversationSummary[] {
    return workspace.chats.map((conversation) => ({
        id: conversation.id,
        title: conversationTitle(conversation),
        messageCount: conversation.messages.length,
        active: conversation.id === workspace.activeId,
    }));
}

type ConversationStoreValue = {
    storageKey: string | null;
    workspace: ConversationWorkspace;
    chats: ConversationSummary[];
    activeChat: Conversation;
    storageError: boolean;
    updateChat: (id: string, update: (conversation: Conversation) => Conversation, immediate?: boolean) => void;
    switchChat: (id: string) => void;
    newChat: () => string | null;
    deleteChat: (id: string) => void;
    clearLocalChats: () => void;
};

const ConversationStoreContext = createContext<ConversationStoreValue | null>(null);

export function AiConversationsProvider({ children }: { children: ReactNode }) {
    const { currentUser, isAuthenticated } = useAuth();
    const storageKey = isAuthenticated ? storageKeyForUser(currentUser?.id) : null;
    return (
        <ConversationStore key={storageKey ?? "anonymous"} storageKey={storageKey}>
            {children}
        </ConversationStore>
    );
}

function ConversationStore({ children, storageKey }: { children: ReactNode; storageKey: string | null }) {
    const [workspace, setWorkspace] = useState(() => loadWorkspace(storageKey));
    const workspaceRef = useRef(workspace);
    const [storageError, setStorageError] = useState(false);
    const saveTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
    const dirty = useRef(false);

    const flushSave = useCallback((): boolean => {
        if (saveTimer.current !== null) clearTimeout(saveTimer.current);
        saveTimer.current = null;
        if (!storageKey || !dirty.current) return true;
        try {
            const serialized = JSON.stringify(workspaceRef.current);
            if (serialized.length > MAX_STORED_LENGTH) throw new Error("Chat storage limit reached");
            window.sessionStorage.setItem(storageKey, serialized);
            const localChats = workspaceRef.current.chats.filter((chat) => !chat.sessionOnly);
            if (localChats.length) {
                const activeId = localChats.some((chat) => chat.id === workspaceRef.current.activeId)
                    ? workspaceRef.current.activeId
                    : localChats[0]!.id;
                window.localStorage.setItem(storageKey, JSON.stringify({ version: 1, activeId, chats: localChats }));
            } else window.localStorage.removeItem(storageKey);
            dirty.current = false;
            return true;
        } catch {
            return false;
        }
    }, [storageKey]);

    const commit = useCallback(
        (next: ConversationWorkspace, immediate = false) => {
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
            flushSave();
        };
    }, [flushSave]);

    const updateChat = useCallback(
        (id: string, update: (conversation: Conversation) => Conversation, immediate = false) => {
            const previous = workspaceRef.current;
            commit(
                {
                    ...previous,
                    chats: previous.chats.map((conversation) => {
                        if (conversation.id !== id) return conversation;
                        const next = update(conversation);
                        return {
                            ...next,
                            sessionOnly: conversation.sessionOnly || next.sessionOnly,
                        };
                    }),
                },
                immediate,
            );
        },
        [commit],
    );

    const switchChat = useCallback(
        (id: string) => {
            if (!workspaceRef.current.chats.some((conversation) => conversation.id === id)) return;
            commit({ ...workspaceRef.current, activeId: id }, true);
        },
        [commit],
    );

    const newChat = useCallback((): string | null => {
        if (workspaceRef.current.chats.length >= MAX_CHATS) return null;
        const next = emptyConversation();
        commit({ version: 1, activeId: next.id, chats: [next, ...workspaceRef.current.chats] }, true);
        return next.id;
    }, [commit]);

    const deleteChat = useCallback(
        (id: string) => {
            const previous = workspaceRef.current;
            const remaining = previous.chats.filter((conversation) => conversation.id !== id);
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
        },
        [commit],
    );

    const clearLocalChats = useCallback(() => {
        if (saveTimer.current !== null) clearTimeout(saveTimer.current);
        saveTimer.current = null;
        dirty.current = false;
        const next = emptyWorkspace();
        workspaceRef.current = next;
        setWorkspace(next);
        try {
            if (storageKey) window.localStorage.removeItem(storageKey);
            if (storageKey) window.sessionStorage.removeItem(storageKey);
            setStorageError(false);
        } catch {
            setStorageError(true);
        }
    }, [storageKey]);

    const activeChat =
        workspace.chats.find((conversation) => conversation.id === workspace.activeId) ?? workspace.chats[0]!;
    const chats = useMemo(() => summarizeWorkspace(workspace), [workspace]);

    const value = useMemo<ConversationStoreValue>(
        () => ({
            storageKey,
            workspace,
            chats,
            activeChat,
            storageError,
            updateChat,
            switchChat,
            newChat,
            deleteChat,
            clearLocalChats,
        }),
        [
            activeChat,
            chats,
            clearLocalChats,
            deleteChat,
            newChat,
            storageError,
            storageKey,
            switchChat,
            updateChat,
            workspace,
        ],
    );

    return <ConversationStoreContext.Provider value={value}>{children}</ConversationStoreContext.Provider>;
}

export function useAiConversations(): ConversationStoreValue {
    const value = useContext(ConversationStoreContext);
    if (!value) throw new Error("AiConversationsProvider is required");
    return value;
}
