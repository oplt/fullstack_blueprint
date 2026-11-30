import { apiFetch } from "@/lib/api";

export type Provider = "telegram" | "whatsapp";
export type JobStatus =
    | "pending"
    | "generating"
    | "ready_to_send"
    | "sending"
    | "accepted"
    | "failed"
    | "uncertain"
    | "cancelled";

export type Channel = {
    provider: Provider;
    configured: boolean;
    linked: boolean;
    address_hint: string | null;
    last_inbound_at: string | null;
    window_open: boolean | null;
    installation_hint: string | null;
};

export type Pair = {
    pair_id: string;
    command: string;
    destination: string;
    expires_at: string;
};

export type PairView = {
    pair_id: string;
    provider: Provider;
    status: "pending" | "pending_confirmation" | "consumed" | "expired" | "cancelled";
    expires_at: string;
    remote_address_hint: string | null;
    remote_name: string | null;
};

export type Message = {
    id: string;
    provider: Provider;
    direction: "inbound" | "outbound";
    status: JobStatus;
    text: string;
    reply: string | null;
    error: string | null;
    delivery_status: string | null;
    provider_message_id: string | null;
    created_at: string;
    provider_accepted_at: string | null;
    delivered_at: string | null;
};

export type MessagePage = {
    items: Message[];
    next_cursor: string | null;
};

export type MessageFilters = {
    provider?: Provider;
    direction?: "inbound" | "outbound";
    status?: JobStatus;
    limit?: number;
    cursor?: string | null;
};

export type Installation = {
    id: string;
    provider: Provider;
    label: string;
    status: string;
    health_status: string;
    generation: number;
    remote_account_hint: string | null;
    webhook_secret_configured: boolean;
    webhook_path: string;
    last_checked_at: string | null;
    created_at: string;
    error_code: string | null;
};

export type InstallationCredentials = {
    telegram_token?: string;
    telegram_webhook_secret?: string;
    whatsapp_token?: string;
    whatsapp_phone_id?: string;
    whatsapp_app_secret?: string;
    whatsapp_verify_token?: string;
    whatsapp_graph_version?: string;
    whatsapp_display_number?: string;
};

export type InstallationInput = InstallationCredentials & {
    provider: Provider;
    label?: string;
};

export type MessagingHealth = {
    enabled: boolean;
    worker_healthy: boolean;
    installations: number;
    degraded_reasons: string[];
};

function query(params: Record<string, string | number | undefined | null>): string {
    const search = new URLSearchParams();
    for (const [key, value] of Object.entries(params)) {
        if (value !== undefined && value !== null && value !== "") search.set(key, String(value));
    }
    const encoded = search.toString();
    return encoded ? `?${encoded}` : "";
}

export const messagingApi = {
    channels: (signal?: AbortSignal) =>
        apiFetch<Channel[]>("/messaging/channels", { signal, cache: "no-store" }),
    messages: (filters: MessageFilters = {}, signal?: AbortSignal) =>
        apiFetch<MessagePage>(`/messaging/messages${query(filters)}`, { signal, cache: "no-store" }),
    pair: (provider: Provider) =>
        apiFetch<Pair>("/messaging/pair", { method: "POST", body: JSON.stringify({ provider }) }),
    pairStatus: (pairId: string, signal?: AbortSignal) =>
        apiFetch<PairView>(`/messaging/pair/${encodeURIComponent(pairId)}`, { signal, cache: "no-store" }),
    confirmPair: (pairId: string) =>
        apiFetch<void>(`/messaging/pair/${encodeURIComponent(pairId)}/confirm`, { method: "POST" }),
    cancelPair: (pairId: string) =>
        apiFetch<void>(`/messaging/pair/${encodeURIComponent(pairId)}`, { method: "DELETE" }),
    disconnect: (provider: Provider) => apiFetch<void>(`/messaging/channels/${provider}`, { method: "DELETE" }),
    send: (provider: Provider, text: string, request_id: string) =>
        apiFetch<Message>("/messaging/messages", {
            method: "POST",
            body: JSON.stringify({ provider, text, request_id }),
        }),
    health: (signal?: AbortSignal) =>
        apiFetch<MessagingHealth>("/messaging/health", { signal, cache: "no-store" }),
    installations: (signal?: AbortSignal) =>
        apiFetch<Installation[]>("/messaging/installations", { signal, cache: "no-store" }),
    createInstallation: (input: InstallationInput) =>
        apiFetch<Installation>("/messaging/installations", {
            method: "POST",
            body: JSON.stringify(input),
        }),
    testInstallation: (id: string) =>
        apiFetch<{ healthy: boolean; error_code: string | null }>(
            `/messaging/installations/${encodeURIComponent(id)}/test`,
            { method: "POST" },
        ),
    rotateInstallation: (id: string, input: InstallationCredentials) =>
        apiFetch<Installation>(`/messaging/installations/${encodeURIComponent(id)}/rotate`, {
            method: "POST",
            body: JSON.stringify(input),
        }),
    revokeInstallation: (id: string) =>
        apiFetch<void>(`/messaging/installations/${encodeURIComponent(id)}`, { method: "DELETE" }),
};
