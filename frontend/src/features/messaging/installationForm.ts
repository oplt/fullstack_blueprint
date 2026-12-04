import type { InstallationCredentials, Provider } from "@/api/messaging";

export type FormState = TelegramFormState | WhatsAppFormState;

export type InstallationScope = "deployment" | "personal" | "organization";

export type TelegramFormState = {
    provider: "telegram";
    label: string;
    scope: InstallationScope;
    organization_id: string;
    allow_text: boolean;
    telegram_token: string;
    telegram_webhook_secret: string;
};

export type WhatsAppFormState = {
    provider: "whatsapp";
    label: string;
    scope: InstallationScope;
    organization_id: string;
    allow_text: boolean;
    whatsapp_token: string;
    whatsapp_phone_id: string;
    whatsapp_app_secret: string;
    whatsapp_verify_token: string;
    whatsapp_graph_version: string;
    whatsapp_display_number: string;
};

/** Only the secret-bearing fields, used to clear inputs after a failure. */
export type TelegramSecrets = Pick<TelegramFormState, "telegram_token" | "telegram_webhook_secret">;
export type WhatsAppSecrets = Pick<
    WhatsAppFormState,
    "whatsapp_token" | "whatsapp_app_secret" | "whatsapp_verify_token"
>;

const LABEL_MAX = 120;
const TELEGRAM_TOKEN_PATTERN = /^\d+:[A-Za-z0-9_-]+$/;
const TELEGRAM_SECRET_PATTERN = /^[A-Za-z0-9_-]{8,256}$/;
const WHATSAPP_PHONE_ID_PATTERN = /^\d{10,64}$/;
const WHATSAPP_GRAPH_VERSION_PATTERN = /^v(1[8-9]|2[0-5])\.\d{1,2}$/;
const WHATSAPP_DISPLAY_PATTERN = /^\+?[\d\s().-]{7,64}$/;

export function emptyForm(provider: "telegram"): TelegramFormState;
export function emptyForm(provider: "whatsapp"): WhatsAppFormState;
export function emptyForm(provider: Provider): FormState;
export function emptyForm(provider: Provider): FormState {
    if (provider === "telegram") {
        return {
            provider,
            label: "",
            scope: "deployment",
            organization_id: "",
            allow_text: true,
            telegram_token: "",
            telegram_webhook_secret: "",
        };
    }
    return {
        provider,
        label: "",
        scope: "deployment",
        organization_id: "",
        allow_text: true,
        whatsapp_token: "",
        whatsapp_phone_id: "",
        whatsapp_app_secret: "",
        whatsapp_verify_token: "",
        whatsapp_graph_version: "",
        whatsapp_display_number: "",
    };
}

/**
 * Serialize only the fields owned by the selected provider. The backend
 * forbids extra credential fields, so this must stay a discriminated union.
 */
export function credentialsOf(form: FormState): InstallationCredentials {
    if (form.provider === "telegram") {
        return {
            telegram_token: form.telegram_token.trim(),
            telegram_webhook_secret: form.telegram_webhook_secret.trim(),
        };
    }
    return {
        whatsapp_token: form.whatsapp_token.trim(),
        whatsapp_phone_id: form.whatsapp_phone_id.trim(),
        whatsapp_app_secret: form.whatsapp_app_secret.trim(),
        whatsapp_verify_token: form.whatsapp_verify_token.trim(),
        whatsapp_graph_version: form.whatsapp_graph_version.trim(),
        whatsapp_display_number: form.whatsapp_display_number.trim(),
    };
}

/** Clear only write-only secrets, preserving label and non-secret metadata. */
export function clearSecrets(form: FormState): FormState {
    if (form.provider === "telegram") {
        return { ...form, telegram_token: "", telegram_webhook_secret: "" };
    }
    return {
        ...form,
        whatsapp_token: "",
        whatsapp_app_secret: "",
        whatsapp_verify_token: "",
    };
}

export function credentialsValid(form: FormState): boolean {
    if (form.provider === "telegram") return telegramCredentialsValid(form);
    return whatsappCredentialsValid(form);
}

function labelValid(label: string): boolean {
    return label.trim().length <= LABEL_MAX;
}

function boundedNoSpace(value: string, min: number, max: number): boolean {
    return value.length >= min && value.length <= max && !/\s/.test(value);
}

function displayNumberValid(value: string): boolean {
    const digits = value.replace(/\D/g, "");
    return WHATSAPP_DISPLAY_PATTERN.test(value) && digits.length >= 8 && digits.length <= 15;
}

function telegramCredentialsValid(form: TelegramFormState): boolean {
    const token = form.telegram_token.trim();
    const secret = form.telegram_webhook_secret.trim();
    return (
        labelValid(form.label) &&
        matches(token, TELEGRAM_TOKEN_PATTERN, 512) &&
        matches(secret, TELEGRAM_SECRET_PATTERN, 256)
    );
}

function whatsappCredentialsValid(form: WhatsAppFormState): boolean {
    return (
        labelValid(form.label) &&
        boundedNoSpace(form.whatsapp_token.trim(), 8, 4096) &&
        WHATSAPP_PHONE_ID_PATTERN.test(form.whatsapp_phone_id.trim()) &&
        boundedNoSpace(form.whatsapp_app_secret.trim(), 8, 512) &&
        boundedNoSpace(form.whatsapp_verify_token.trim(), 8, 256) &&
        WHATSAPP_GRAPH_VERSION_PATTERN.test(form.whatsapp_graph_version.trim()) &&
        form.whatsapp_graph_version.trim().length <= 16 &&
        // The API cannot verify the display number, so a complete number is
        // required instead of allowing an empty placeholder.
        displayNumberValid(form.whatsapp_display_number.trim())
    );
}

function matches(value: string, pattern: RegExp, maxLength: number): boolean {
    return value.length > 0 && value.length <= maxLength && pattern.test(value);
}
