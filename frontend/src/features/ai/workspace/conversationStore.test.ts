import { beforeEach, describe, expect, it } from "vitest";
import {
    conversationTitle,
    emptyConversation,
    emptyWorkspace,
    loadWorkspace,
    storageKeyForUser,
    summarizeWorkspace,
    type ConversationWorkspace,
} from "./conversationStore";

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
    beforeEach(() => window.localStorage.clear());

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
