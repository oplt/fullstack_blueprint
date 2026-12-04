import { useMutation } from "@tanstack/react-query";
import { useEffect, useState, type FormEvent } from "react";
import { type Provider } from "@/api/messaging";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { FormField } from "@/components/ui/form-field";
import { CredentialFields } from "./CredentialFields";
import { clearSecrets, credentialsValid, emptyForm, type FormState } from "./installationForm";
import { errorText } from "./messagingModel";

const CREDENTIAL_GUIDANCE: Record<Provider, string> = {
    telegram:
        "Create the bot with BotFather. Choose a long webhook secret and use the same value when registering the webhook.",
    whatsapp:
        "Use the Meta WhatsApp Business phone number ID, full international display number, access token, app secret and the verify token configured in Meta.",
};

function saveAllowed(pending: boolean, valid: boolean, rotating: boolean, confirmed: boolean): boolean {
    return !pending && valid && (!rotating || confirmed);
}

function saveLabel(pending: boolean, rotating: boolean): string {
    if (pending) return "Saving…";
    return rotating ? "Save rotated credentials" : "Add installation";
}

export function CredentialForm({
    provider,
    initialLabel = "",
    rotating = false,
    onSave,
    onCancel,
    onPendingChange,
}: {
    provider: Provider;
    initialLabel?: string;
    rotating?: boolean;
    onSave: (form: FormState) => Promise<unknown>;
    onCancel: () => void;
    onPendingChange?: (pending: boolean) => void;
}) {
    const [form, setForm] = useState<FormState>(() => ({ ...emptyForm(provider), label: initialLabel }));
    const [confirmed, setConfirmed] = useState(false);
    const [error, setError] = useState("");
    const save = useMutation({
        gcTime: 0,
        retry: false,
        mutationFn: onSave,
        onSuccess: () => {
            setForm(clearSecrets(form));
            save.reset();
            onCancel();
        },
        onError: (cause) => {
            setError(errorText(cause));
            // Keep the provider and non-secret metadata, drop only secrets.
            setForm((current) => clearSecrets(current));
            save.reset();
        },
    });
    const valid =
        credentialsValid(form) &&
        (form.scope !== "organization" || form.organization_id.trim().length > 0);
    const pending = save.isPending;

    useEffect(() => {
        onPendingChange?.(pending);
        return () => {
            if (pending) onPendingChange?.(false);
        };
    }, [onPendingChange, pending]);

    // Never retain mutation state (which may briefly hold credentials) after close.
    function cancel() {
        setForm(clearSecrets(form));
        onCancel();
    }

    function submit(event: FormEvent<HTMLFormElement>) {
        event.preventDefault();
        if (form.provider !== provider) return;
        if (!saveAllowed(save.isPending, valid, rotating, confirmed)) return;
        setError("");
        save.mutate(form);
    }
    return (
        <form className="grid gap-3" onSubmit={submit}>
            <fieldset disabled={save.isPending} className="grid min-w-0 gap-3">
                {!rotating && (
                    <>
                        <FormField
                            id={`label-${provider}`}
                            label="Label (optional)"
                            required={false}
                            maxLength={120}
                            value={form.label}
                            onChange={(event) => setForm({ ...form, label: event.target.value })}
                        />
                        <FormField
                            id={`scope-${provider}`}
                            as="select"
                            label="Installation scope"
                            value={form.scope}
                            onChange={(event) =>
                                setForm({
                                    ...form,
                                    scope: event.target.value as typeof form.scope,
                                })
                            }
                        >
                            <option value="deployment">Deployment (existing behavior)</option>
                            <option value="personal">Personal (owner only)</option>
                            <option value="organization">Organization (members only)</option>
                        </FormField>
                        {form.scope === "organization" && (
                            <FormField
                                id={`organization-${provider}`}
                                label="Organization ID"
                                required
                                maxLength={64}
                                value={form.organization_id}
                                onChange={(event) =>
                                    setForm({ ...form, organization_id: event.target.value })
                                }
                            />
                        )}
                        <label className="flex items-start gap-2">
                            <Checkbox
                                checked={form.allow_text}
                                onCheckedChange={(value) =>
                                    setForm({ ...form, allow_text: Boolean(value) })
                                }
                            />
                            Allow text messages through this installation.
                        </label>
                    </>
                )}
                <p className="text-sm text-muted-foreground">{CREDENTIAL_GUIDANCE[provider]}</p>
                <CredentialFields
                    form={form}
                    setForm={setForm}
                    idPrefix={`${rotating ? "rotate" : "create"}-${provider}`}
                />
                {rotating && (
                    <label className="flex items-start gap-2">
                        <Checkbox checked={confirmed} onCheckedChange={(value) => setConfirmed(Boolean(value))} />I
                        understand that existing phone links must be paired again.
                    </label>
                )}
            </fieldset>
            {error && <p role="alert">{error}</p>}
            {save.isPending && (
                <p role="status" className="text-sm text-muted-foreground">
                    Saving credentials… Keep this dialog open until the save completes.
                </p>
            )}
            <div className="flex flex-wrap gap-2">
                <Button type="submit" disabled={!saveAllowed(save.isPending, valid, rotating, confirmed)}>
                    {saveLabel(save.isPending, rotating)}
                </Button>
                <Button type="button" variant="ghost" disabled={save.isPending} onClick={cancel}>
                    Cancel
                </Button>
            </div>
        </form>
    );
}
