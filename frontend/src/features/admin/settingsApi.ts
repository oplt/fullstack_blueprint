import { apiFetch, type ApiRequestOptions } from "@/lib/api";

export type ConfigEntry = {
    key: string;
    value: string;
    value_type: string;
    description: string | null;
    requires_restart: boolean;
    is_custom: boolean;
    is_secret: boolean;
};

export type ConfigSettingsResponse = {
    items: ConfigEntry[];
    notice: string;
};

export type ConfigSettingsUpdateRequest = {
    items: Array<{
        key: string;
        value: string;
    }>;
};

export async function getConfigSettings(options?: ApiRequestOptions): Promise<ConfigSettingsResponse> {
    return apiFetch("/settings/config", options);
}

export async function updateConfigSettings(payload: ConfigSettingsUpdateRequest): Promise<ConfigSettingsResponse> {
    return apiFetch("/settings/config", {
        method: "PUT",
        body: JSON.stringify(payload),
    });
}
