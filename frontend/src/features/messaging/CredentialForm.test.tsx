import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { CredentialForm } from "./CredentialForm";

function renderForm(onSave: (form: unknown) => Promise<unknown>, provider: "telegram" | "whatsapp" = "whatsapp") {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    return render(
        <QueryClientProvider client={client}>
            <CredentialForm provider={provider} onSave={onSave} onCancel={vi.fn()} />
        </QueryClientProvider>,
    );
}

async function fillWhatsApp() {
    const user = userEvent.setup();
    await user.type(screen.getByLabelText("Access token"), "access-token");
    await user.type(screen.getByLabelText("Phone number ID"), "1234567890");
    await user.type(screen.getByLabelText("App secret"), "app-secret");
    await user.type(screen.getByLabelText("Verify token"), "verify-token");
    await user.type(screen.getByLabelText("Graph API version"), "v21.0");
    await user.type(screen.getByLabelText("Display number"), "+32 470 000 001");
    return user;
}

describe("CredentialForm failure recovery", () => {
    it("keeps the WhatsApp provider and non-secret metadata after a failed rotate", async () => {
        const onSave = vi.fn().mockRejectedValue(new Error("rotated failed"));
        renderForm(onSave);
        const user = await fillWhatsApp();
        await user.click(screen.getByRole("button", { name: "Add installation" }));

        await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("rotated failed"));
        expect(screen.queryByLabelText("Bot token")).not.toBeInTheDocument();
        expect(screen.getByLabelText("Phone number ID")).toHaveValue("1234567890");
        expect(screen.getByLabelText("Graph API version")).toHaveValue("v21.0");
        expect(screen.getByLabelText("Display number")).toHaveValue("+32 470 000 001");
        expect(screen.getByLabelText("Access token")).toHaveValue("");
        expect(screen.getByLabelText("App secret")).toHaveValue("");
        expect(screen.getByLabelText("Verify token")).toHaveValue("");
    });

    it("serializes only provider-owned credential fields", async () => {
        const onSave = vi.fn().mockResolvedValue(undefined);
        renderForm(onSave);
        const user = await fillWhatsApp();
        await user.click(screen.getByRole("button", { name: "Add installation" }));

        await waitFor(() => expect(onSave).toHaveBeenCalledTimes(1));
        const payload = onSave.mock.calls[0]?.[0];
        expect(payload).toMatchObject({ provider: "whatsapp", whatsapp_phone_id: "1234567890" });
        expect(payload).not.toHaveProperty("telegram_token");
        expect(payload).not.toHaveProperty("telegram_webhook_secret");
    });
});
