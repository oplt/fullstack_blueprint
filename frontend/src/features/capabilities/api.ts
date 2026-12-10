import { apiFetch, type ApiRequestOptions } from "@/lib/api";

export type CapabilityAvailability = {
    available_features: string[];
    speech: { enabled: boolean; max_duration_seconds: number; max_audio_bytes: number };
};

export function getCapabilityAvailability(options?: ApiRequestOptions): Promise<CapabilityAvailability> {
    return apiFetch("/capabilities", options);
}
