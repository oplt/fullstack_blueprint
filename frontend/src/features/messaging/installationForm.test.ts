import { describe, expect, it } from "vitest";
import { clearSecrets, credentialsOf, credentialsValid, emptyForm, type WhatsAppFormState } from "./installationForm";

describe("provider credential forms", () => {
    it("only serializes Telegram credentials for a Telegram installation", () => {
        const form = {
            ...emptyForm("telegram"),
            telegram_token: "12345:secret",
            telegram_webhook_secret: "webhook-secret",
        };

        expect(credentialsValid(form)).toBe(true);
        expect(credentialsOf(form)).toEqual({
            telegram_token: "12345:secret",
            telegram_webhook_secret: "webhook-secret",
        });
    });

    it("requires a complete WhatsApp phone identity and valid Graph version", () => {
        expect(emptyForm("whatsapp")).toHaveProperty("whatsapp_graph_version", "");
        const form: WhatsAppFormState = {
            ...emptyForm("whatsapp"),
            provider: "whatsapp",
            label: "",
            whatsapp_token: "access-token",
            whatsapp_phone_id: "1234567890",
            whatsapp_app_secret: "app-secret",
            whatsapp_verify_token: "verify-token",
            whatsapp_graph_version: "v21.0",
            whatsapp_display_number: "+32 470 000 001",
        };
        expect(credentialsValid(form)).toBe(true);
        expect(credentialsValid({ ...form, whatsapp_display_number: "" })).toBe(false);
        expect(credentialsValid({ ...form, whatsapp_display_number: "+32 470 000 001" })).toBe(true);
        expect(credentialsValid({ ...form, whatsapp_token: "short" })).toBe(false);
        expect(credentialsOf(form)).toHaveProperty("whatsapp_phone_id", "1234567890");
        expect(credentialsOf(form)).not.toHaveProperty("telegram_token");
        expect(credentialsValid({ ...form, whatsapp_graph_version: "v21" })).toBe(false);
        expect(credentialsValid({ ...form, whatsapp_phone_id: "1234" })).toBe(false);
        expect(credentialsValid({ ...form, whatsapp_verify_token: "short" })).toBe(false);
        expect(credentialsValid({ ...form, whatsapp_graph_version: "v9999.0" })).toBe(false);
        expect(credentialsValid({ ...form, label: "x".repeat(121) })).toBe(false);
        expect(clearSecrets(form)).toEqual({
            ...form,
            whatsapp_token: "",
            whatsapp_app_secret: "",
            whatsapp_verify_token: "",
        });
    });

    it("clears Telegram secrets while preserving the installation label", () => {
        const form = {
            ...emptyForm("telegram"),
            label: "Support bot",
            telegram_token: `12345:${"x".repeat(20)}`,
            telegram_webhook_secret: "fixture-value",
        };
        expect(credentialsValid(form)).toBe(true);
        expect(credentialsValid({ ...form, telegram_webhook_secret: "bad space" })).toBe(false);
        expect(clearSecrets(form)).toEqual({ ...form, telegram_token: "", telegram_webhook_secret: "" });
    });
});
