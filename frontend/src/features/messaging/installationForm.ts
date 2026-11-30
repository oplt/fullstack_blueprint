import type { InstallationCredentials, Provider } from "@/api/messaging";

export type FormState = Record<string, string>;

export function emptyForm(provider: Provider): FormState {
    return {
        provider,
        label: "",
        telegram_token: "",
        telegram_webhook_secret: "",
        whatsapp_token: "",
        whatsapp_phone_id: "",
        whatsapp_app_secret: "",
        whatsapp_verify_token: "",
        whatsapp_graph_version: "v21.0",
        whatsapp_display_number: "",
    };
}

export function credentialsOf(form: FormState): InstallationCredentials {
    return {
        telegram_token: form.telegram_token,
        telegram_webhook_secret: form.telegram_webhook_secret,
        whatsapp_token: form.whatsapp_token,
        whatsapp_phone_id: form.whatsapp_phone_id,
        whatsapp_app_secret: form.whatsapp_app_secret,
        whatsapp_verify_token: form.whatsapp_verify_token,
        whatsapp_graph_version: form.whatsapp_graph_version,
        whatsapp_display_number: form.whatsapp_display_number,
    };
}
