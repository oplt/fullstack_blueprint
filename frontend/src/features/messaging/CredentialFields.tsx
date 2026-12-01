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
    if (form.provider === "telegram") {
        return (
            <>
                <FormField
                    id={`${idPrefix}-telegram-token`}
                    label="Bot token"
                    description="Write-only. Format: bot id, colon, token. Never displayed after saving."
                    type="password"
                    autoComplete="off"
                    spellCheck={false}
                    required
                    minLength={8}
                    maxLength={512}
                    value={form.telegram_token}
                    onChange={(event) => setForm({ ...form, telegram_token: event.target.value })}
                />
                <FormField
                    id={`${idPrefix}-telegram-secret`}
                    label="Webhook secret"
                    description="8–256 letters, digits, hyphens or underscores. Sent as X-Telegram-Bot-Api-Secret-Token."
                    type="password"
                    autoComplete="off"
                    spellCheck={false}
                    required
                    minLength={8}
                    maxLength={256}
                    value={form.telegram_webhook_secret}
                    onChange={(event) => setForm({ ...form, telegram_webhook_secret: event.target.value })}
                />
            </>
        );
    }
    return (
        <>
            <FormField
                id={`${idPrefix}-wa-token`}
                label="Access token"
                description="Write-only Meta Cloud API token. Never displayed after saving."
                type="password"
                autoComplete="off"
                spellCheck={false}
                required
                minLength={8}
                maxLength={4096}
                value={form.whatsapp_token}
                onChange={(event) => setForm({ ...form, whatsapp_token: event.target.value })}
            />
            <FormField
                id={`${idPrefix}-wa-phone`}
                label="Phone number ID"
                description="Meta WhatsApp Business phone number ID (10–64 digits), not the display number."
                inputMode="numeric"
                autoComplete="off"
                required
                minLength={10}
                maxLength={64}
                value={form.whatsapp_phone_id}
                onChange={(event) => setForm({ ...form, whatsapp_phone_id: event.target.value })}
            />
            <FormField
                id={`${idPrefix}-wa-app-secret`}
                label="App secret"
                description="Used to verify X-Hub-Signature-256. Write-only."
                type="password"
                autoComplete="off"
                spellCheck={false}
                required
                minLength={8}
                maxLength={512}
                value={form.whatsapp_app_secret}
                onChange={(event) => setForm({ ...form, whatsapp_app_secret: event.target.value })}
            />
            <FormField
                id={`${idPrefix}-wa-verify`}
                label="Verify token"
                description="8–256 characters. Must match the value configured in the Meta app webhook settings."
                type="password"
                autoComplete="off"
                spellCheck={false}
                required
                minLength={8}
                maxLength={256}
                value={form.whatsapp_verify_token}
                onChange={(event) => setForm({ ...form, whatsapp_verify_token: event.target.value })}
            />
            <FormField
                id={`${idPrefix}-wa-version`}
                label="Graph API version"
                description="Supported values are v18.0 through v25.x."
                autoComplete="off"
                required
                maxLength={16}
                placeholder="v21.0"
                value={form.whatsapp_graph_version}
                onChange={(event) => setForm({ ...form, whatsapp_graph_version: event.target.value })}
            />
            <FormField
                id={`${idPrefix}-wa-display`}
                label="Display number"
                description="Full international number, for example +32 470 000 001. Required until the API verifies a number."
                type="tel"
                inputMode="tel"
                autoComplete="off"
                required
                minLength={7}
                maxLength={64}
                value={form.whatsapp_display_number}
                onChange={(event) => setForm({ ...form, whatsapp_display_number: event.target.value })}
            />
        </>
    );
}
