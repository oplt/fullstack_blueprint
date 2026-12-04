import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { messagingApi, type InstallationInput, type Provider } from "@/api/messaging";
import { Button } from "@/components/ui/button";
import { queryKeys } from "@/lib/queryKeys";
import { CredentialForm } from "./CredentialForm";
import { InstallationCard } from "./InstallationCard";
import { credentialsOf, type FormState } from "./installationForm";
import { errorText } from "./messagingModel";

export function MessagingInstallations({
    provider,
    userId,
    onBusyChange,
}: {
    provider: Provider;
    userId: string;
    onBusyChange?: (busy: boolean) => void;
}) {
    const client = useQueryClient();
    const [creating, setCreating] = useState(false);
    const query = useQuery({
        queryKey: queryKeys.messaging.installations(userId),
        queryFn: ({ signal }) => messagingApi.installations(signal),
        enabled: Boolean(userId),
        gcTime: 0,
        staleTime: 0,
    });
    async function refresh() {
        await Promise.all([
            client.invalidateQueries({ queryKey: queryKeys.messaging.installations(userId) }),
            client.invalidateQueries({ queryKey: queryKeys.messaging.channels(userId) }),
            client.invalidateQueries({ queryKey: queryKeys.messaging.messages(userId) }),
            client.invalidateQueries({ queryKey: queryKeys.messaging.health(userId) }),
            client.invalidateQueries({ queryKey: queryKeys.messaging.readiness(userId) }),
        ]);
    }
    async function create(form: FormState) {
        if (form.provider !== provider) throw new Error("Credential form provider mismatch");
        const input: InstallationInput = {
            provider: form.provider,
            label: form.label,
            scope: form.scope,
            organization_id: form.scope === "organization" ? form.organization_id.trim() : null,
            allow_text: form.allow_text,
            ...credentialsOf(form),
        };
        await messagingApi.createInstallation(input);
        await refresh();
        setCreating(false);
    }
    const items = query.data?.filter((item) => item.provider === provider) ?? [];
    return (
        <div className="grid min-w-0 gap-3">
            {query.isPending && <p role="status">Loading installations…</p>}
            {query.isError && (
                <div role="alert">
                    <p>{errorText(query.error)}</p>
                    <Button type="button" variant="outline" onClick={() => void query.refetch()}>
                        Retry
                    </Button>
                </div>
            )}
            {query.isSuccess && items.length === 0 && (
                <p className="text-sm text-muted-foreground">
                    No explicit installation. Environment-managed credentials may still be configured.
                </p>
            )}
            {items.map((installation) => (
                <InstallationCard
                    key={installation.id}
                    installation={installation}
                    refresh={refresh}
                    onBusyChange={onBusyChange}
                />
            ))}
            {query.isSuccess &&
                (creating ? (
                    <CredentialForm
                        key={`create-${provider}`}
                        provider={provider}
                        onSave={create}
                        onCancel={() => setCreating(false)}
                        onPendingChange={onBusyChange}
                    />
                ) : (
                    <Button type="button" onClick={() => setCreating(true)}>
                        Add provider installation
                    </Button>
                ))}
        </div>
    );
}
