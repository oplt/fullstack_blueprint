import type { AiStreamEvent, AiWorkspaceState } from "./types";

type Base = AiWorkspaceState & { seenEventIds: string[] };

function messageAdded(base: Base, event: Extract<AiStreamEvent, { type: "message_started" }>): AiWorkspaceState {
    if (base.messages.some((message) => message.id === event.messageId)) return { ...base, status: "streaming" };
    return {
        ...base,
        status: "streaming",
        messages: [
            ...base.messages,
            {
                id: event.messageId,
                role: event.role,
                content: "",
                citations: [],
                streaming: event.role === "assistant",
            },
        ],
    };
}

function textDelta(base: Base, event: Extract<AiStreamEvent, { type: "text_delta" }>): AiWorkspaceState {
    return {
        ...base,
        status: "streaming",
        messages: base.messages.map((message) =>
            message.id === event.messageId
                ? { ...message, content: message.content + event.delta, streaming: true }
                : message,
        ),
    };
}

function citationAdded(base: Base, event: Extract<AiStreamEvent, { type: "citation_added" }>): AiWorkspaceState {
    return {
        ...base,
        messages: base.messages.map((message) =>
            message.id === event.messageId && !message.citations.some((citation) => citation.id === event.citation.id)
                ? { ...message, citations: [...message.citations, event.citation] }
                : message,
        ),
    };
}

function finish(base: Base, status: AiWorkspaceState["status"], error?: string): AiWorkspaceState {
    return { ...base, status, error, messages: base.messages.map((message) => ({ ...message, streaming: false })) };
}

const handlers: Record<AiStreamEvent["type"], (base: Base, event: AiStreamEvent) => AiWorkspaceState> = {
    run_started: (base) => ({ ...base, status: "streaming", error: undefined }),
    message_started: (base, event) => messageAdded(base, event as Extract<AiStreamEvent, { type: "message_started" }>),
    text_delta: (base, event) => textDelta(base, event as Extract<AiStreamEvent, { type: "text_delta" }>),
    tool_call_started: (base, event) => {
        const call = event as Extract<AiStreamEvent, { type: "tool_call_started" }>;
        return {
            ...base,
            status: "streaming",
            toolCalls: [
                ...base.toolCalls.filter((tool) => tool.id !== call.toolCallId),
                { id: call.toolCallId, name: call.name, input: call.input, status: "running" },
            ],
        };
    },
    tool_call_completed: (base, event) => {
        const call = event as Extract<AiStreamEvent, { type: "tool_call_completed" }>;
        return {
            ...base,
            toolCalls: base.toolCalls.map((tool) =>
                tool.id === call.toolCallId ? { ...tool, output: call.output, status: call.status } : tool,
            ),
        };
    },
    approval_requested: (base, event) => {
        const approval = event as Extract<AiStreamEvent, { type: "approval_requested" }>;
        return {
            ...base,
            approvals: [
                ...base.approvals.filter((item) => item.id !== approval.approvalId),
                {
                    id: approval.approvalId,
                    title: approval.title,
                    description: approval.description,
                    actionLabel: approval.actionLabel,
                },
            ],
        };
    },
    approval_resolved: (base, event) => {
        const approval = event as Extract<AiStreamEvent, { type: "approval_resolved" }>;
        return {
            ...base,
            approvals: base.approvals.map((item) =>
                item.id === approval.approvalId
                    ? { ...item, approved: approval.approved, reason: approval.reason }
                    : item,
            ),
        };
    },
    citation_added: (base, event) => citationAdded(base, event as Extract<AiStreamEvent, { type: "citation_added" }>),
    artifact_created: (base, event) => {
        const artifact = event as Extract<AiStreamEvent, { type: "artifact_created" }>;
        if (base.artifacts.some((item) => item.id === artifact.artifact.id)) return base;
        return { ...base, artifacts: [...base.artifacts, artifact.artifact] };
    },
    usage_updated: (base, event) => {
        const usage = event as Extract<AiStreamEvent, { type: "usage_updated" }>;
        return {
            ...base,
            usage: {
                ...base.usage,
                inputTokens: usage.inputTokens ?? base.usage?.inputTokens,
                outputTokens: usage.outputTokens ?? base.usage?.outputTokens,
                totalTokens: usage.totalTokens ?? base.usage?.totalTokens,
                estimatedCostMicros: usage.estimatedCostMicros ?? base.usage?.estimatedCostMicros,
            },
        };
    },
    run_completed: (base) => finish(base, "completed"),
    run_cancelled: (base) => finish(base, "cancelled"),
    run_failed: (base, event) =>
        finish(base, "failed", (event as Extract<AiStreamEvent, { type: "run_failed" }>).message),
};

export function reduceAiWorkspaceEvent(state: AiWorkspaceState, event: AiStreamEvent): AiWorkspaceState {
    if (event.eventId && state.seenEventIds.includes(event.eventId)) return state;
    const seenEventIds = event.eventId ? [...state.seenEventIds, event.eventId].slice(-500) : state.seenEventIds;
    const base: Base = { ...state, runId: event.runId, seenEventIds };
    const handler = handlers[event.type];
    return handler ? handler(base, event) : base;
}
