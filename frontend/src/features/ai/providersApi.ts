import { apiFetch, type ApiRequestOptions } from "@/lib/api";
import type { AiProviderDescriptor, AiProviderTestResponse } from "@/lib/generated/types";

export type { AiProviderDescriptor, AiProviderTestResponse };

export async function listProviders(options?: ApiRequestOptions): Promise<AiProviderDescriptor[]> {
    return apiFetch("/ai/providers", options);
}

export async function testProvider(providerKey: string): Promise<AiProviderTestResponse> {
    return apiFetch(`/ai/providers/${encodeURIComponent(providerKey)}/test`, { method: "POST" });
}
