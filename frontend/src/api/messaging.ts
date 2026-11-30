import { apiFetch } from "@/lib/api";

export type Provider = "telegram" | "whatsapp";
export type Channel = {
    provider: Provider;
    configured: boolean;
    linked: boolean;
    address_hint: string | null;
    last_inbound_at: string | null;
};
export type Pair = { command: string; destination: string; expires_at: string };
export type Message = {
    id: string;
    provider: Provider;
    direction: "inbound" | "outbound";
    status: "queued" | "processing" | "sent" | "failed" | "uncertain";
    text: string;
    reply: string | null;
    error: string | null;
    created_at: string;
};

export const messagingApi = {
    channels: (signal?: AbortSignal) => apiFetch<Channel[]>("/messaging/channels", { signal, cache: "no-store" }),
    messages: (signal?: AbortSignal) => apiFetch<Message[]>("/messaging/messages", { signal, cache: "no-store" }),
    pair: (provider: Provider) =>
        apiFetch<Pair>("/messaging/pair", { method: "POST", body: JSON.stringify({ provider }) }),
    disconnect: (provider: Provider) => apiFetch<void>(`/messaging/channels/${provider}`, { method: "DELETE" }),
    send: (provider: Provider, text: string, request_id: string) =>
        apiFetch<Message>("/messaging/messages", {
            method: "POST",
            body: JSON.stringify({ provider, text, request_id }),
        }),
};
