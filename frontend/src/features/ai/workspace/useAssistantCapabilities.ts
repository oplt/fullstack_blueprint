import { useQuery } from "@tanstack/react-query";
import { apiFetch } from "@/lib/api";
import { QUERY_STALE_TIMES } from "@/lib/queryTiming";
import type { AiAssistantCapabilities, AiAssistantIntentMode } from "@/lib/generated/types";

export type AssistantIntentModeId = AiAssistantIntentMode["id"];
export type AssistantIntentModeStatus = AiAssistantIntentMode;
export type AssistantCapabilities = AiAssistantCapabilities;

export function useAssistantCapabilities() {
    return useQuery({
        queryKey: ["ai", "assistant", "capabilities"],
        queryFn: ({ signal }) => apiFetch<AssistantCapabilities>("/ai/assistant/capabilities", { signal }),
        staleTime: QUERY_STALE_TIMES.aiOverview,
        retry: false,
    });
}
