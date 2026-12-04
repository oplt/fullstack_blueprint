import type {
    Channel as ApiChannel,
    QueueDiagnostics,
    PairResponse as ApiPair,
    PairView as ApiPairView,
    InstallationView as ApiInstallation,
    InstallationRotate as ApiCredentials,
    InstallationCreate as ApiInstallationInput,
    MessagingHealth as ApiHealth,
    MessagePage as ApiMessagePage,
    backend__modules__messaging__schemas__JobResponse as ApiMessage,
    ResendRequest,
    SendRequest,
    WebhookView as ApiWebhook,
} from "@/lib/generated/types";
import { apiFetch } from "@/lib/api";

export type Provider = ApiChannel["provider"];
export type JobStatus = ApiMessage["status"];

export type Channel = ApiChannel;

export type Pair = ApiPair;

export type PairView = ApiPairView;

export type Message = ApiMessage;
export type MessagePage = ApiMessagePage;

export type MessageFilters = {
    provider?: Provider;
    direction?: "inbound" | "outbound";
    status?: JobStatus;
    installation_id?: string;
    delivery_status?: "accepted" | "delivered" | "read" | "failed" | "uncertain";
    limit?: number;
    cursor?: string | null;
};

export type Installation = ApiInstallation;

export type InstallationCredentials = ApiCredentials;

export type InstallationInput = ApiInstallationInput;

export type MessagingHealth = ApiHealth;
export type WebhookStatus = ApiWebhook;

function query(params: Record<string, string | number | undefined | null>): string {
    const search = new URLSearchParams();
    for (const [key, value] of Object.entries(params)) {
        if (value !== undefined && value !== null && value !== "") search.set(key, String(value));
    }
    const encoded = search.toString();
    return encoded ? `?${encoded}` : "";
}

export const messagingApi = {
    diagnostics: (signal?: AbortSignal) =>
        apiFetch<QueueDiagnostics>("/messaging/diagnostics", { signal, cache: "no-store" }),
    channels: (signal?: AbortSignal) => apiFetch<Channel[]>("/messaging/channels", { signal, cache: "no-store" }),
    messages: (filters: MessageFilters = {}, signal?: AbortSignal) =>
        apiFetch<MessagePage>(`/messaging/messages${query(filters)}`, { signal, cache: "no-store" }),
    pair: (provider: Provider, installation_id?: string) =>
        apiFetch<Pair>("/messaging/pair", { method: "POST", body: JSON.stringify({ provider, installation_id }) }),
    currentPair: (provider: Provider, signal?: AbortSignal) =>
        apiFetch<PairView | null>(`/messaging/pair/current/${provider}`, { signal, cache: "no-store" }),
    pairStatus: (pairId: string, signal?: AbortSignal) =>
        apiFetch<PairView>(`/messaging/pair/${encodeURIComponent(pairId)}`, { signal, cache: "no-store" }),
    confirmPair: (pairId: string) =>
        apiFetch<void>(`/messaging/pair/${encodeURIComponent(pairId)}/confirm`, { method: "POST" }),
    cancelPair: (pairId: string) =>
        apiFetch<void>(`/messaging/pair/${encodeURIComponent(pairId)}`, { method: "DELETE" }),
    disconnect: (provider: Provider) => apiFetch<void>(`/messaging/channels/${provider}`, { method: "DELETE" }),
    send: (request: SendRequest) =>
        apiFetch<Message>("/messaging/messages", {
            method: "POST",
            body: JSON.stringify(request),
        }),
    resend: (jobId: string, request: ResendRequest) =>
        apiFetch<Message>(`/messaging/messages/${encodeURIComponent(jobId)}/resend`, {
            method: "POST",
            body: JSON.stringify(request),
        }),
    cancel: (jobId: string) =>
        apiFetch<Message>(`/messaging/messages/${encodeURIComponent(jobId)}/cancel`, {
            method: "POST",
        }),
    testReadiness: () => apiFetch<boolean>("/messaging/readiness/test", { method: "POST" }),
    readiness: (signal?: AbortSignal) => apiFetch<string[]>("/messaging/readiness", { signal, cache: "no-store" }),
    health: (signal?: AbortSignal) => apiFetch<MessagingHealth>("/messaging/health", { signal, cache: "no-store" }),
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
    configureWebhook: (id: string) =>
        apiFetch<WebhookStatus>(`/messaging/installations/${encodeURIComponent(id)}/webhook`, {
            method: "POST",
        }),
    inspectWebhook: (id: string, signal?: AbortSignal) =>
        apiFetch<WebhookStatus>(`/messaging/installations/${encodeURIComponent(id)}/webhook`, {
            signal,
            cache: "no-store",
        }),
    rotateInstallation: (id: string, input: InstallationCredentials) =>
        apiFetch<Installation>(`/messaging/installations/${encodeURIComponent(id)}/rotate`, {
            method: "POST",
            body: JSON.stringify(input),
        }),
    revokeInstallation: (id: string) =>
        apiFetch<void>(`/messaging/installations/${encodeURIComponent(id)}`, { method: "DELETE" }),
};
