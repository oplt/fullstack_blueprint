import { describe, expect, it } from "vitest";
import { changedConfigEntries, reconcileConfigDrafts } from "./settingsModel";

describe("admin settings model", () => {
    it("submits only changed settings", () => {
        const items = [
            { key: "SMTP_FROM", value: "old@example.com" },
            { key: "REQUIRE_EMAIL_VERIFICATION", value: "false" },
        ];
        expect(
            changedConfigEntries(items, {
                SMTP_FROM: "new@example.com",
                REQUIRE_EMAIL_VERIFICATION: "false",
            }),
        ).toEqual([{ key: "SMTP_FROM", value: "new@example.com" }]);
    });

    it("reconciles server updates without overwriting local edits", () => {
        expect(
            reconcileConfigDrafts(
                { SMTP_FROM: "edited@example.com", STORAGE_MAX_OBJECT_BYTES: "100" },
                { SMTP_FROM: "old@example.com", STORAGE_MAX_OBJECT_BYTES: "100" },
                { SMTP_FROM: "server@example.com", STORAGE_MAX_OBJECT_BYTES: "75", NEW_SETTING: "new" },
            ),
        ).toEqual({
            SMTP_FROM: "edited@example.com",
            STORAGE_MAX_OBJECT_BYTES: "75",
            NEW_SETTING: "new",
        });
    });
});
