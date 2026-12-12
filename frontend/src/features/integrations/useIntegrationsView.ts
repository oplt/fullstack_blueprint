import { notify } from "../../lib/notify";
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { z } from "zod";
import {
    createApiKey,
    createWebhook,
    deleteWebhook,
    listApiKeysPage,
    listWebhooksPage,
    revokeApiKey,
    testWebhook,
    updateWebhook,
    type WebhookEndpoint,
} from "@/features/integrations/api";
import { queryKeys } from "../../lib/queryKeys";
import { useMutationErrorToast } from "../../lib/useMutationErrorToast";
import { useCapabilityAvailability } from "../capabilities/hooks";
import type { Paginated } from "@/lib/api";

const urlSchema = z.string().url("Enter a valid URL (https://...)");
export function useIntegrationsView() {
    const [activeTab, setActiveTab] = useState("connections");
    const [apiKeyPage, setApiKeyPage] = useState(0);
    const [webhookPage, setWebhookPage] = useState(0);
    const client = useQueryClient();
    const toastError = useMutationErrorToast();
    const capabilitiesQuery = useCapabilityAvailability();
    const features = capabilitiesQuery.data?.available_features ?? [];
    const enabled = {
        apiKeys: features.includes("api_keys"),
        webhooks: features.includes("webhooks"),
    };
    const apiKeysQuery = useQuery({
        queryKey: [...queryKeys.integrations.apiKeys, apiKeyPage],
        queryFn: ({ signal }) => listApiKeysPage(apiKeyPage, { signal }),
        enabled: enabled.apiKeys && activeTab === "api-keys",
    });
    const webhooksQuery = useQuery({
        queryKey: [...queryKeys.integrations.webhooks, webhookPage],
        queryFn: ({ signal }) => listWebhooksPage(webhookPage, { signal }),
        enabled: enabled.webhooks && activeTab === "webhooks",
    });
    const [apiKeyName, setApiKeyName] = useState("");
    const [apiKeyNameError, setApiKeyNameError] = useState<string | null>(null);
    const [revealedKey, setRevealedKey] = useState<string | null>(null);
    const [webhookDraft, setWebhookDraft] = useState({ target_url: "", description: "", events: "platform.test" });
    const [webhookUrlError, setWebhookUrlError] = useState<string | null>(null);
    const [revealedWebhookSecret, setRevealedWebhookSecret] = useState<string | null>(null);
    const [lastWebhookResult, setLastWebhookResult] = useState("");
    const createApiKeyMutation = useMutation({
        mutationFn: createApiKey,
        onSuccess: async (data) => {
            setApiKeyName("");
            setRevealedKey(data.plaintext_key);
            await client.invalidateQueries({ queryKey: queryKeys.integrations.apiKeys });
        },
        onError: (e: any) => toastError(e, "Failed to create API key."),
    });
    const revokeApiKeyMutation = useMutation({
        mutationFn: revokeApiKey,
        onSuccess: async () => {
            await client.invalidateQueries({ queryKey: queryKeys.integrations.apiKeys });
            notify({ message: "API key revoked.", severity: "success" });
        },
        onError: (e: any) => toastError(e, "Failed to revoke API key."),
    });
    const createWebhookMutation = useMutation({
        mutationFn: createWebhook,
        onSuccess: async (data) => {
            setWebhookDraft({ target_url: "", description: "", events: "platform.test" });
            setRevealedWebhookSecret(data.signing_secret);
            await client.invalidateQueries({ queryKey: queryKeys.integrations.webhooks });
            notify({ message: "Webhook created.", severity: "success" });
        },
        onError: (e: any) => toastError(e, "Failed to create webhook."),
    });
    const toggleWebhookMutation = useMutation({
        mutationFn: ({ id, is_active }: { id: string; is_active: boolean }) => updateWebhook(id, { is_active }),
        onMutate: async ({ id, is_active }) => {
            await client.cancelQueries({ queryKey: queryKeys.integrations.webhooks });
            const key = [...queryKeys.integrations.webhooks, webhookPage];
            const previous = client.getQueryData<Paginated<WebhookEndpoint>>(key);
            client.setQueryData<Paginated<WebhookEndpoint>>(
                key,
                (old) =>
                    old && { ...old, items: old.items.map((item) => (item.id === id ? { ...item, is_active } : item)) },
            );
            return { previous };
        },
        onError: (e: any, _v: any, context: any) => {
            if (context?.previous)
                client.setQueryData([...queryKeys.integrations.webhooks, webhookPage], context.previous);
            toastError(e, "Failed to update webhook.");
        },
        onSettled: () => void client.invalidateQueries({ queryKey: queryKeys.integrations.webhooks }),
    });
    const deleteWebhookMutation = useMutation({
        mutationFn: deleteWebhook,
        onSuccess: async () => {
            await client.invalidateQueries({ queryKey: queryKeys.integrations.webhooks });
            notify({ message: "Webhook deleted.", severity: "success" });
        },
        onError: (e: any) => toastError(e, "Failed to delete webhook."),
    });
    const testWebhookMutation = useMutation({
        mutationFn: testWebhook,
        onSuccess: (r) =>
            setLastWebhookResult(
                r.delivered
                    ? `Delivered with status ${r.status_code}.`
                    : r.error
                      ? `Delivery failed: ${r.error}`
                      : `Received status ${r.status_code}.`,
            ),
        onError: (e: any) => toastError(e, "Failed to test webhook."),
    });
    const submitWebhook = () => {
        const target_url = webhookDraft.target_url.trim();
        const parsed = urlSchema.safeParse(target_url);
        if (!parsed.success) {
            setWebhookUrlError(parsed.error.issues[0]?.message ?? "Invalid URL");
            return;
        }
        createWebhookMutation.mutate({
            target_url,
            description: webhookDraft.description.trim() || undefined,
            events: webhookDraft.events
                .split(",")
                .map((item) => item.trim())
                .filter(Boolean),
        });
    };
    return {
        activeTab,
        setActiveTab,
        capabilitiesQuery,
        enabled,
        apiKeysQuery,
        apiKeyPage,
        setApiKeyPage,
        webhooksQuery,
        webhookPage,
        setWebhookPage,
        apiKeyName,
        setApiKeyName,
        apiKeyNameError,
        setApiKeyNameError,
        revealedKey,
        webhookDraft,
        setWebhookDraft,
        webhookUrlError,
        setWebhookUrlError,
        revealedWebhookSecret,
        lastWebhookResult,
        createApiKeyMutation,
        revokeApiKeyMutation,
        createWebhookMutation,
        toggleWebhookMutation,
        deleteWebhookMutation,
        testWebhookMutation,
        submitWebhook,
    };
}
export type IntegrationsViewModel = ReturnType<typeof useIntegrationsView>;
