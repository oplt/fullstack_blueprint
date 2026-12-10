import type { Query, QueryClient, QueryFilters } from "@tanstack/react-query";

export type RagDocumentListParams = {
    projectId?: string;
    limit: number;
    offset: number;
};

export type RagChunkListParams = {
    documentId: string;
    limit: number;
    offset: number;
    contentMode: "snippet" | "full";
};

export type RagQueryListParams = {
    limit: number;
    offset: number;
};

export const queryKeys = {
    assistant: {
        approval: (runId: string, approvalId: string) => ["assistant", "approval", runId, approvalId] as const,
        pendingApproval: (conversationId: string) => ["assistant", "pending-approval", conversationId] as const,
    },
    auth: {
        all: ["auth"] as const,
        me: ["auth", "me"] as const,
    },
    users: {
        all: ["users"] as const,
        me: ["users", "me"] as const,
        profile: ["users", "profile"] as const,
        sessions: ["users", "sessions"] as const,
        directory: ["users", "directory"] as const,
    },
    notifications: {
        all: ["notifications"] as const,
        preferences: ["notifications", "preferences"] as const,
    },
    projects: {
        all: ["projects"] as const,
        detail: (projectId: string) => ["projects", projectId] as const,
        tasks: (projectId: string) => ["projects", projectId, "tasks"] as const,
        summary: (projectId: string) => ["projects", projectId, "summary"] as const,
        members: (projectId: string) => ["projects", projectId, "members"] as const,
    },
    calendar: {
        all: ["calendar", "items"] as const,
        items: (start: string, end: string) => ["calendar", "items", start, end] as const,
    },
    meetings: {
        audio: (recordingId: string) => ["meetings", "audio", recordingId] as const,
        all: ["meetings"] as const,
        detail: (meetingId: string) => ["meetings", meetingId] as const,
        transcript: (meetingId: string) => ["meetings", meetingId, "transcript"] as const,
        analysis: (meetingId: string) => ["meetings", meetingId, "analysis"] as const,
    },
    admin: {
        all: ["admin"] as const,
        users: (page: number, search: string) => ["admin", "users", page, search] as const,
    },
    platform: {
        all: ["platform"] as const,
        metadata: ["platform", "metadata"] as const,
        plans: ["platform", "plans"] as const,
        subscription: ["platform", "subscription"] as const,
        apiKeys: ["platform", "api-keys"] as const,
        webhooks: ["platform", "webhooks"] as const,
        featureFlags: ["platform", "feature-flags"] as const,
        admin: {
            config: ["platform", "admin", "config"] as const,
            plans: ["platform", "admin", "plans"] as const,
            featureFlags: ["platform", "admin", "feature-flags"] as const,
            emailTemplates: ["platform", "admin", "email-templates"] as const,
        },
    },
    mcp: {
        all: ["mcp"] as const,
        servers: (userId: string) => ["mcp", userId, "servers"] as const,
        connections: (userId: string) => ["mcp", userId, "connections"] as const,
        activity: (userId: string, connectionId: string) => ["mcp", userId, "activity", connectionId] as const,
    },
    messaging: {
        all: ["messaging"] as const,
        channels: (userId: string) => ["messaging", userId, "channels"] as const,
        messages: (userId: string, filters: Record<string, unknown> = {}) =>
            ["messaging", userId, "messages", filters] as const,
        installations: (userId: string) => ["messaging", userId, "installations"] as const,
        health: (userId: string) => ["messaging", userId, "health"] as const,
        readiness: (userId: string) => ["messaging", userId, "readiness"] as const,
        pair: (userId: string, pairId: string) => ["messaging", userId, "pair", pairId] as const,
    },
    settings: {
        config: ["settings", "config"] as const,
        database: ["settings", "database"] as const,
    },
    observability: {
        links: ["observability", "links"] as const,
        status: ["observability", "status"] as const,
    },
    ai: {
        all: ["ai"] as const,
        overview: ["ai", "overview"] as const,
        reviews: ["ai", "reviews"] as const,
        evaluationRuns: ["ai", "evaluation-runs"] as const,
        promptVersions: (templateId: string) => ["ai", "prompt-versions", templateId] as const,
        datasetCases: (datasetId: string) => ["ai", "dataset-cases", datasetId] as const,
        providers: ["ai", "providers"] as const,
        runs: (params?: Record<string, unknown>) => ["ai", "runs", params ?? {}] as const,
    },
    rag: {
        all: ["rag"] as const,
        documents: (params: RagDocumentListParams) => ["rag", "documents", params] as const,
        documentsAll: ["rag", "documents"] as const,
        document: (documentId: string) => ["rag", "document", documentId] as const,
        chunks: (params: RagChunkListParams) => ["rag", "chunks", params] as const,
        chunksAll: ["rag", "chunks"] as const,
        job: (jobId: string) => ["rag", "job", jobId] as const,
        queries: (params: RagQueryListParams) => ["rag", "queries", params] as const,
        queriesAll: ["rag", "queries"] as const,
    },
    memory: {
        all: ["memory"] as const,
        list: (params?: Record<string, unknown>) => ["memory", "list", params ?? {}] as const,
        detail: (memoryId: string, actorId = "") => ["memory", "detail", memoryId, actorId] as const,
        audit: (offset = 0, actorId = "") => ["memory", "audit", offset, actorId] as const,
        history: (memoryId: string, offset = 0, actorId = "") =>
            ["memory", "history", memoryId, offset, actorId] as const,
        versions: (memoryId: string, actorId = "") => ["memory", "versions", memoryId, actorId] as const,
        search: (query: string, params?: Record<string, unknown>) => ["memory", "search", query, params ?? {}] as const,
    },
    agent: {
        all: ["agent"] as const,
        runs: ["agent", "runs"] as const,
        run: (runId: string) => ["agent", "run", runId] as const,
    },
} as const;

export async function invalidateUserIdentity(queryClient: QueryClient) {
    await Promise.all([
        queryClient.invalidateQueries({ queryKey: queryKeys.auth.me }),
        queryClient.invalidateQueries({ queryKey: queryKeys.users.me }),
    ]);
}

export async function invalidateAiOverview(queryClient: QueryClient) {
    await queryClient.invalidateQueries({ queryKey: queryKeys.ai.overview });
}

const identityScopedQueries: QueryFilters = {
    predicate: ({ queryKey }) => {
        // Only deployment metadata is shared across identities.
        const metadataKey = queryKeys.platform.metadata;
        return queryKey.length !== metadataKey.length || !metadataKey.every((part, index) => part === queryKey[index]);
    },
};

function isAuthSessionQuery(query: Query): boolean {
    const authKey = queryKeys.auth.me;
    return query.queryKey.length === authKey.length && authKey.every((part, index) => part === query.queryKey[index]);
}

// Sign-in publishes the new identity into auth.me. Keep that query (and its
// observer) alive while clearing the previous identity's data, otherwise the
// subsequent setQueryData creates a fresh query the mounted observer never sees.
const identityScopedQueriesExceptSession: QueryFilters = {
    predicate: (query) => !isAuthSessionQuery(query) && Boolean(identityScopedQueries.predicate?.(query)),
};

export function clearUserSessionCache(queryClient: QueryClient): Promise<void> {
    const cancellation = queryClient.cancelQueries(identityScopedQueries);
    queryClient.removeQueries(identityScopedQueries);
    queryClient.getMutationCache().clear();
    return cancellation;
}

/** Synchronous identity-transition variant used by sign-in handlers. */
export function resetUserSessionCache(queryClient: QueryClient): void {
    void queryClient.cancelQueries(identityScopedQueries);
    queryClient.removeQueries(identityScopedQueriesExceptSession);
    queryClient.getMutationCache().clear();
}
