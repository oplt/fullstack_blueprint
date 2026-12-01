import { beforeEach, describe, expect, it, vi } from "vitest";
import { createElement, type ReactNode } from "react";
import { act, renderHook } from "@testing-library/react";
import {
    conversationTitle,
    emptyConversation,
    emptyWorkspace,
    loadWorkspace,
    storageKeyForUser,
    summarizeWorkspace,
    type ConversationWorkspace,
    AiConversationsProvider,
    useAiConversations,
} from "./conversationStore";

const identity = vi.hoisted(() => ({ id: "first" as string | null }));
vi.mock("@/features/identity/authContext", () => ({
    useAuth: () => ({ currentUser: identity.id ? { id: identity.id } : null, isAuthenticated: Boolean(identity.id) }),
}));

function workspaceWithConversation(): ConversationWorkspace {
    const conversation = {
        ...emptyConversation(),
        messages: [
            { id: "u1", role: "user" as const, content: "Summarize the release notes", citations: [] },
            { id: "a1", role: "assistant" as const, content: "The release is ready.", citations: [] },
        ],
    };
    return { version: 1, activeId: conversation.id, chats: [conversation] };
}

describe("conversation store helpers", () => {
    beforeEach(() => {
        window.localStorage.clear();
        window.sessionStorage.clear();
        identity.id = "first";
    });

    it("isolates pending saves across account switching and logout", () => {
        const wrapper = ({ children }: { children: ReactNode }) =>
            createElement(AiConversationsProvider, null, children);
        const { result, rerender } = renderHook(() => useAiConversations(), { wrapper });
        act(() =>
            result.current.updateChat(result.current.activeChat.id, (chat) => ({
                ...chat,
                draft: "first user private draft",
            })),
        );
        identity.id = "second";
        rerender();
        expect(result.current.activeChat.draft).toBe("");
        expect(loadWorkspace(storageKeyForUser("first")).chats[0].draft).toBe("first user private draft");
        expect(loadWorkspace(storageKeyForUser("second")).chats[0].draft).toBe("");
        identity.id = null;
        rerender();
        expect(result.current.storageKey).toBeNull();
        expect(result.current.activeChat.draft).toBe("");
    });

    it("stores session-only conversations only in session storage and deletes both copies", () => {
        const wrapper = ({ children }: { children: ReactNode }) =>
            createElement(AiConversationsProvider, null, children);
        const { result } = renderHook(() => useAiConversations(), { wrapper });
        act(() =>
            result.current.updateChat(
                result.current.activeChat.id,
                (chat) => ({ ...chat, sessionOnly: true, draft: "external private content" }),
                true,
            ),
        );
        const key = storageKeyForUser("first")!;
        expect(window.localStorage.getItem(key)).toBeNull();
        expect(window.sessionStorage.getItem(key)).toContain("external private content");
        act(() => result.current.clearLocalChats());
        expect(window.sessionStorage.getItem(key)).toBeNull();
    });

    it("migrates legacy MCP conversations without losing their privacy boundary", () => {
        const key = storageKeyForUser("first")!;
        const legacy = {
            version: 1,
            activeId: "legacy-chat",
            chats: [
                {
                    id: "legacy-chat",
                    draft: "",
                    messages: [],
                    assistantMode: "mcp",
                    mcpConnectionId: "connection-1",
                    sessionOnly: false,
                },
            ],
        };
        window.localStorage.setItem(key, JSON.stringify(legacy));
        const migrated = loadWorkspace(key);
        expect(migrated.chats[0]).toMatchObject({ id: "legacy-chat", sessionOnly: true });
        expect(migrated.chats[0]).not.toHaveProperty("assistantMode");
        expect(migrated.chats[0]).not.toHaveProperty("mcpConnectionId");
        window.localStorage.removeItem(key);
    });

    it("builds user-scoped storage keys", () => {
        expect(storageKeyForUser("user/one")).toBe("blueprint:ai-chat:v1:user%2Fone");
        expect(storageKeyForUser(null)).toBeNull();
    });

    it("summarizes titles and message counts", () => {
        const workspace = workspaceWithConversation();
        expect(conversationTitle(workspace.chats[0])).toBe("Summarize the release notes");
        expect(summarizeWorkspace(workspace)).toEqual([
            {
                id: workspace.chats[0].id,
                title: "Summarize the release notes",
                messageCount: 2,
                active: true,
            },
        ]);
    });

    it("round-trips persisted workspaces and rejects invalid transcripts", () => {
        const key = storageKeyForUser("user-1")!;
        const workspace = workspaceWithConversation();
        window.localStorage.setItem(key, JSON.stringify(workspace));
        expect(loadWorkspace(key).chats[0].messages).toHaveLength(2);

        window.localStorage.setItem(
            key,
            JSON.stringify({
                version: 1,
                activeId: workspace.chats[0].id,
                chats: [
                    {
                        ...workspace.chats[0],
                        messages: [{ id: "a1", role: "assistant", content: "Out of order", citations: [] }],
                    },
                ],
            }),
        );
        expect(loadWorkspace(key).chats[0].messages).toHaveLength(0);
    });

    it("falls back to a fresh workspace when storage is empty", () => {
        expect(emptyWorkspace().chats).toHaveLength(1);
        expect(loadWorkspace(null).chats).toHaveLength(1);
    });
});
