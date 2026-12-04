import type { JobStatus, Provider } from "@/api/messaging";

export const PROVIDER_LABELS: Record<Provider, string> = {
    telegram: "Telegram",
    whatsapp: "WhatsApp",
};

export const STATUS_LABELS: Record<JobStatus, string> = {
    pending: "Waiting",
    generating: "Generating",
    ready_to_send: "Ready to send",
    sending: "Sending",
    accepted: "Accepted by provider",
    failed: "Failed",
    uncertain: "Uncertain — not retried",
    cancelled: "Cancelled",
};

export const DELIVERY_LABELS: Record<string, string> = {
    accepted: "Provider accepted",
    delivered: "Delivered to device",
    read: "Read by recipient",
    failed: "Delivery failed",
    uncertain: "Delivery uncertain — never auto-retried",
};

const PENDING_STATUSES: JobStatus[] = ["pending", "generating", "ready_to_send", "sending"];

export function isPending(status: JobStatus): boolean {
    return PENDING_STATUSES.includes(status);
}

export function errorText(error: unknown): string {
    return error instanceof Error ? error.message : "Request failed";
}

export function safeCode(code: string | null): string {
    if (!code) return "";
    return code.replaceAll("_", " ");
}
