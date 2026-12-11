import { beforeEach, describe, expect, it, vi } from "vitest";
import { apiFetch } from "@/lib/api";
import { messagingApi } from "./messaging";

vi.mock("@/lib/api", () => ({ apiFetch: vi.fn() }));
const fetchMock = vi.mocked(apiFetch);

beforeEach(() => {
    fetchMock.mockReset();
});

describe("messaging transport", () => {
    it("encodes filters, preserves zero limits and omits empty cursor values", async () => {
        const signal = new AbortController().signal;
        await messagingApi.messages({ installation_id: "a/b & c", limit: 0, cursor: "" }, signal);
        expect(fetchMock).toHaveBeenLastCalledWith("/messaging/messages?installation_id=a%2Fb+%26+c&limit=0", {
            signal,
            cache: "no-store",
        });
        await messagingApi.messages();
        expect(fetchMock).toHaveBeenLastCalledWith("/messaging/messages", {
            signal: undefined,
            cache: "no-store",
        });
    });

    it("passes cancellation and bypasses cached operational data", async () => {
        const signal = new AbortController().signal;
        const reads = [
            [() => messagingApi.diagnostics(signal), "/diagnostics"],
            [() => messagingApi.channels(signal), "/channels"],
            [() => messagingApi.currentPair("telegram", signal), "/pair/current/telegram"],
            [() => messagingApi.pairStatus("a/b", signal), "/pair/a%2Fb"],
            [() => messagingApi.readiness(signal), "/readiness"],
            [() => messagingApi.health(signal), "/health"],
            [() => messagingApi.installations(signal), "/installations"],
            [() => messagingApi.inspectWebhook("a/b", signal), "/installations/a%2Fb/webhook"],
        ] as const;
        for (const [read, path] of reads) {
            await read();
            expect(fetchMock).toHaveBeenLastCalledWith(`/messaging${path}`, { signal, cache: "no-store" });
        }
    });

    it("escapes identifiers on pair, delivery and installation actions", async () => {
        const actions = [
            [() => messagingApi.confirmPair("a/b"), "/pair/a%2Fb/confirm", "POST"],
            [() => messagingApi.cancelPair("a/b"), "/pair/a%2Fb", "DELETE"],
            [() => messagingApi.disconnect("telegram"), "/channels/telegram", "DELETE"],
            [() => messagingApi.cancel("a/b"), "/messages/a%2Fb/cancel", "POST"],
            [() => messagingApi.testReadiness(), "/readiness/test", "POST"],
            [() => messagingApi.testInstallation("a/b"), "/installations/a%2Fb/test", "POST"],
            [() => messagingApi.configureWebhook("a/b"), "/installations/a%2Fb/webhook", "POST"],
            [() => messagingApi.revokeInstallation("a/b"), "/installations/a%2Fb", "DELETE"],
        ] as const;
        for (const [action, path, method] of actions) {
            await action();
            expect(fetchMock).toHaveBeenLastCalledWith(`/messaging${path}`, { method });
        }
    });

    it("serializes reviewed bindings, idempotency keys and credential generations", async () => {
        const send = { provider: "telegram", binding_id: "binding", request_id: "stable", text: "hello" } as const;
        await messagingApi.send(send);
        expect(fetchMock).toHaveBeenLastCalledWith("/messaging/messages", {
            method: "POST",
            body: JSON.stringify(send),
        });
        const resend = { binding_id: "binding", request_id: "stable", acknowledge_duplicate: true };
        await messagingApi.resend("a/b", resend);
        expect(fetchMock).toHaveBeenLastCalledWith("/messaging/messages/a%2Fb/resend", {
            method: "POST",
            body: JSON.stringify(resend),
        });
        const credentials = { expected_generation: 3, telegram_token: "test-token" };
        await messagingApi.rotateInstallation("a/b", credentials);
        expect(fetchMock).toHaveBeenLastCalledWith("/messaging/installations/a%2Fb/rotate", {
            method: "POST",
            body: JSON.stringify(credentials),
        });
        await messagingApi.createInstallation({ provider: "telegram", label: "personal" });
        expect(fetchMock).toHaveBeenLastCalledWith("/messaging/installations", {
            method: "POST",
            body: JSON.stringify({ provider: "telegram", label: "personal" }),
        });
        await messagingApi.pair("telegram", "installation");
        expect(fetchMock).toHaveBeenLastCalledWith("/messaging/pair", {
            method: "POST",
            body: JSON.stringify({ provider: "telegram", installation_id: "installation" }),
        });
    });

    it("preserves rejected transport errors for callers", async () => {
        const error = new Error("offline");
        fetchMock.mockRejectedValue(error);
        await expect(messagingApi.channels()).rejects.toBe(error);
    });
});
