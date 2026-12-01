import { useQuery } from "@tanstack/react-query";
import { z } from "zod";
import { apiFetch } from "@/lib/api";
import { queryKeys } from "@/lib/queryKeys";
import type { AssistantApprovalPreview } from "@/lib/generated/types";
import type { Conversation } from "./conversationStore";

const previewSchema = z.object({
    run_id: z.string().min(1), approval_id: z.string().min(1),
    tool_identifier: z.string().min(1), tool_version: z.number().int().positive(),
    parameters: z.record(z.string(), z.unknown()), expires_at: z.string().min(1),
});

export function useAssistantApproval(chat: Conversation, update: (id: string, change: (chat: Conversation) => Conversation, immediate?: boolean) => void) {
    const pending = chat.pendingApproval;
    const query = useQuery({
        queryKey: queryKeys.assistant.approval(pending?.runId ?? "", pending?.approvalId ?? ""),
        enabled: Boolean(pending), retry: false,
        queryFn: async ({ signal }): Promise<AssistantApprovalPreview> => previewSchema.parse(await apiFetch<unknown>(`/ai/runs/${encodeURIComponent(pending!.runId)}/approvals/${encodeURIComponent(pending!.approvalId)}`, { signal })),
    });
    const data = !query.isError && pending && query.data?.approval_id === pending.approvalId ? query.data : null;
    return {
        ...query,
        approval: data ? { runId: data.run_id, approvalId: data.approval_id, toolIdentifier: data.tool_identifier, parameters: data.parameters, expiresAt: data.expires_at, chatId: chat.id } : null,
        setPending: (chatId: string, value: Conversation["pendingApproval"] | null) => update(chatId, (current) => ({ ...current, pendingApproval: value ?? undefined }), true),
    };
}
