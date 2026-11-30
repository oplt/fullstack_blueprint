import { FormField } from "@/components/ui/form-field";
import type { FormState } from "./installationForm";

export function CredentialFields({
    form,
    setForm,
    idPrefix,
}: {
    form: FormState;
    setForm: (form: FormState) => void;
    idPrefix: string;
}) {
    const update = (key: string, value: string) => setForm({ ...form, [key]: value });
    if (form.provider === "telegram") {
        return (
            <>
                <FormField
                    id={`${idPrefix}-telegram-token`}
                    label="Bot token"
                    description="Write-only. Never displayed after saving."
                    type="password"
                    autoComplete="off"
                    value={form.telegram_token}
                    onChange={(event) => update("telegram_token", event.target.value)}
                />
                <FormField
                    id={`${idPrefix}-telegram-secret`}
                    label="Webhook secret"
                    description="Sent as X-Telegram-Bot-Api-Secret-Token. Use a long random value."
                    type="password"
                    autoComplete="off"
                    value={form.telegram_webhook_secret}
                    onChange={(event) => update("telegram_webhook_secret", event.target.value)}
                />
            </>
        );
    }
    return (
        <>
            <FormField
                id={`${idPrefix}-wa-token`}
                label="Access token"
                description="Write-only Meta Cloud API token."
                type="password"
                autoComplete="off"
                value={form.whatsapp_token}
                onChange={(event) => update("whatsapp_token", event.target.value)}
            />
            <FormField
                id={`${idPrefix}-wa-phone`}
                label="Phone number ID"
                value={form.whatsapp_phone_id}
                onChange={(event) => update("whatsapp_phone_id", event.target.value)}
            />
            <FormField
                id={`${idPrefix}-wa-app-secret`}
                label="App secret"
                description="Used to verify X-Hub-Signature-256."
                type="password"
                autoComplete="off"
                value={form.whatsapp_app_secret}
                onChange={(event) => update("whatsapp_app_secret", event.target.value)}
            />
            <FormField
                id={`${idPrefix}-wa-verify`}
                label="Verify token"
                description="Must match the value configured in the Meta app webhook settings."
                type="password"
                autoComplete="off"
                value={form.whatsapp_verify_token}
                onChange={(event) => update("whatsapp_verify_token", event.target.value)}
            />
            <FormField
                id={`${idPrefix}-wa-version`}
                label="Graph API version"
                value={form.whatsapp_graph_version}
                onChange={(event) => update("whatsapp_graph_version", event.target.value)}
            />
            <FormField
                id={`${idPrefix}-wa-display`}
                label="Display number (optional)"
                value={form.whatsapp_display_number}
                onChange={(event) => update("whatsapp_display_number", event.target.value)}
            />
        </>
    );
}
